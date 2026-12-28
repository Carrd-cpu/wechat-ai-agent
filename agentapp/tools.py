"""Tools are the only source of truth for orders, tickets and handoff."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time

from .storage import now_str


def normalized_issue_text(issue: str) -> str:
    return re.sub(r"\s+", "", issue).strip("，。！？；,.!?;")


_PUNCTUATION = "，。！？；：,.!?;:"
_ANSWER_ERROR = re.compile(r"答错|答成(?!功)|回答.{0,18}(?:不对|不准|错)|乱七八糟|答非所问|问答.{0,6}出错")
_REPEAT = re.compile(r"刚说过|刚才说|还是|同一个|再登记|再补充一遍|重复一遍|又是")
_TOPIC = re.compile(
    r"(?:问(?!题|答)(?:到|了)?|回答|关于|除了|不只是|[，,](?=[^，,]{2,16}那个问答))"
    r"([\u4e00-\u9fffA-Za-z0-9]{2,16}?)"
    r"(?=的(?:问题|时候)|多少|那个|这个|不对|也答|[，,。？?]|$)"
)
_PREFIX_WORDS = re.compile(r"^(?:你好|您好|在吗|请问|请|麻烦|帮我|给我|帮忙|我要|我想|再)+")
_META_WORDS = re.compile(
    r"(?:另外一个问题|另一个问题|还有一个问题|还有一个|另外|麻烦|请帮我|帮我|给我|帮忙"
    r"|再开个工单|开一个工单|开个工单|建一个工单|建个工单|提一个工单|提个工单|提交|登记"
    r"|一下|这个|那个|刚才|刚刚|之前|补充|工单|报修|报障)"
)


def canonical_issue_text(issue: str) -> str:
    text = normalized_issue_text(issue)
    previous = None
    while previous != text:
        previous = text
        text = _PREFIX_WORDS.sub("", text)
        text = _META_WORDS.sub("", text)
        text = text.strip(_PUNCTUATION)
    return text


def issues_similar(left: str, right: str) -> bool:
    """Conservative wording match: identical, contained, or character-bigram Dice >= 0.6."""
    x, y = canonical_issue_text(left), canonical_issue_text(right)
    if not x or not y:
        return False
    if re.findall(r"\d+", x) != re.findall(r"\d+", y):
        return False
    if x == y:
        return True
    if len(x) >= 4 and len(y) >= 4 and (x in y or y in x):
        return True
    if len(x) < 2 or len(y) < 2:
        return False
    left_pairs = {x[i:i + 2] for i in range(len(x) - 1)}
    right_pairs = {y[i:i + 2] for i in range(len(y) - 1)}
    return 2 * len(left_pairs & right_pairs) / (len(left_pairs) + len(right_pairs)) >= 0.6


def repeated_answer_issue(previous: str, text: str) -> bool:
    """A rephrase must refer to the same question and the same kind of answer error."""
    if not (_REPEAT.search(text) and _ANSWER_ERROR.search(previous) and _ANSWER_ERROR.search(text)):
        return False

    def topics(message):
        return {term for term in _TOPIC.findall(message)
                if term not in {"问题", "情况", "客户", "客服", "机器人", "系统"}
                and not re.search(r"总是|不准|答错|错误|不对|失败", term)}

    # 订单归属和单号已由调用方核验。保留真正的数字差异，例如错误码和金额。
    def numbers(message):
        return re.findall(r"\d+", re.sub(r"[A-Za-z]{2}\d{9,}", "", message))

    old = topics(previous)
    return bool(old) and old == topics(text) and numbers(text) == numbers(previous)


def has_ticket_update(updates: list[dict], text: str) -> bool:
    """Use the same duplicate check in the write transaction and its receipt."""
    normalized = normalized_issue_text(text)
    return any(normalized_issue_text(item.get("text", "")) == normalized
               or repeated_answer_issue(item.get("text", ""), text) for item in updates)


class ToolBox:
    def __init__(self, agent: "CustomerServiceAgent"):
        self.agent = agent

    # --- 订单查询 -----------------------------------------------------------
    def query_order(self, order_no: str = "", customer_id: str = "") -> dict:
        orders = self.agent.orders
        if not customer_id or customer_id not in self.agent.customers:
            return {"found": False, "reason": "customer_required"}
        order_no = (order_no or "").strip().upper()
        if order_no:
            for order in orders:
                if order["order_no"].upper() == order_no:
                    # 只能查自己名下的订单，避免把别的客户订单信息返回出去
                    if order["customer_id"] != customer_id:
                        return {"found": False, "reason": "order_not_belong_to_customer", "order_no": order_no}
                    return {"found": True, "match_by": "order_no", "order": order}
            return {"found": False, "reason": "order_no_not_exist", "order_no": order_no}

        candidates = [o for o in orders if o["customer_id"] == customer_id]
        if not candidates:
            return {"found": False, "reason": "no_order_for_customer"}
        active = [o for o in candidates if o["progress"] < 100] or candidates
        # 取进度最高的一笔未完成订单，通常就是客户最关心的那笔
        active.sort(key=lambda o: o["progress"], reverse=True)
        return {
            "found": True,
            "match_by": "customer",
            "order": active[0],
            "other_orders": [o["order_no"] for o in candidates if o is not active[0]],
        }

    # --- 知识库检索 ---------------------------------------------------------
    def search_knowledge(self, query: str = "") -> dict:
        hits = self.agent.kb.search(query or "", tenant_id=self.agent.tenant_id)
        if not hits:
            return {"found": False, "results": []}
        return {
            "found": True,
            "results": [
                {
                    "id": item.get("id", ""),
                    "title": item["title"],
                    "content": item["content"],
                    "score": score,
                }
                for item, score in hits
            ],
        }

    # --- 创建售后工单 -------------------------------------------------------
    def create_ticket(self, customer_id: str, issue: str = "", order_no: str = "", priority: str = "normal",
                      *, active_ticket_no: str = "", separate: bool = False) -> dict:
        if not customer_id or customer_id not in self.agent.customers:
            return {"error": "customer_required"}
        agent = self.agent
        order_no = (order_no or "").strip().upper()
        if order_no:
            order = self.query_order(order_no, customer_id)
            if not order["found"]:
                return {"error": order["reason"]}
        issue = (issue or "").strip()
        normalized_issue = normalized_issue_text(issue)
        if not normalized_issue:
            return {"error": "issue_required"}
        # Compare full reports before truncating their display text. Only open tickets for
        # the same customer and order can absorb a repeat or close rephrase.
        issue_hash = hashlib.sha256(normalized_issue.encode("utf-8")).hexdigest()
        issue_key = canonical_issue_text(issue)

        def build(tickets: list[dict]):
            for ticket in reversed(tickets):
                if (ticket["customer_id"] != customer_id or ticket["order_no"] != order_no
                        or ticket["status"] != "待受理"):
                    continue
                saved_hash = ticket.get("issue_hash")
                # Legacy replies could truncate the issue at 40 characters before storing it.
                legacy_issue = ticket["issue"] if saved_hash is None and len(ticket["issue"]) < 40 else ""
                if separate and saved_hash != issue_hash:
                    continue
                if (saved_hash == issue_hash
                        or normalized_issue_text(legacy_issue) == normalized_issue
                        or (ticket.get("issue_key") and ticket["issue_key"] == issue_key)
                        or (ticket["ticket_no"] == active_ticket_no and repeated_answer_issue(ticket["issue"], issue))
                        or issues_similar(ticket.get("issue", ""), issue)):
                    return {"created": False, "existing": True, "ticket_no": ticket["ticket_no"]}, None
            seq = len(tickets) + 1
            new_ticket = {
                "ticket_no": f"T{time.strftime('%Y%m%d')}{seq:03d}",
                "customer_id": customer_id,
                "order_no": order_no,
                "issue": issue[:80],
                "issue_hash": issue_hash,
                "issue_key": issue_key,
                "priority": priority if priority in ("low", "normal", "high") else "normal",
                "status": "待受理",
                "created": now_str(),
            }
            return {
                "created": True,
                "ticket_no": new_ticket["ticket_no"],
                "priority": new_ticket["priority"],
                "sla": {"high": "30 分钟", "normal": "2 小时", "low": "1 个工作日"}[new_ticket["priority"]],
            }, new_ticket

        try:
            result, ticket = agent.store.reserve_ticket(agent.tenant_id, build)
        except sqlite3.Error:
            return {"error": "ticket_write_failed"}
        if ticket is not None:
            agent.tickets.append(ticket)
        return result

    def append_ticket_update(self, customer_id: str, ticket_no: str, text: str) -> dict:
        if not customer_id or customer_id not in self.agent.customers:
            return {"error": "customer_required"}
        ticket_no = (ticket_no or "").strip()
        text = (text or "").strip()
        normalized = normalized_issue_text(text)
        if not normalized:
            return {"error": "update_required"}
        added = False

        def mutate(ticket: dict) -> bool:
            nonlocal added
            if ticket.get("customer_id") != customer_id or ticket.get("status") != "待受理":
                return False
            updates = ticket.setdefault("updates", [])
            if has_ticket_update(updates, text):
                return True
            updates.append({"text": text[:200], "time": now_str()})
            ticket["updated"] = now_str()
            added = True
            return True

        try:
            updated = self.agent.update_ticket(ticket_no, mutate)
        except sqlite3.Error:
            return {"error": "ticket_write_failed"}
        if updated is None:
            return {"ok": False, "reason": "ticket_not_open"}
        return {
            "ok": True,
            "ticket_no": ticket_no,
            "added": added,
            "updates": len(updated.get("updates", [])),
        }

    def cancel_ticket(self, customer_id: str, ticket_no: str = "") -> dict:
        if not customer_id or customer_id not in self.agent.customers:
            return {"error": "customer_required"}
        ticket_no = (ticket_no or "").strip()
        if not ticket_no:
            for ticket in reversed(self.agent.tickets):
                if ticket.get("customer_id") == customer_id and ticket.get("status") == "待受理":
                    ticket_no = ticket["ticket_no"]
                    break
        if not ticket_no:
            return {"cancelled": False, "reason": "no_open_ticket"}

        def mutate(ticket: dict) -> bool:
            if ticket.get("customer_id") != customer_id or ticket.get("status") != "待受理":
                return False
            ticket["status"] = "已取消"
            ticket["cancelled_at"] = now_str()
            return True

        try:
            updated = self.agent.update_ticket(ticket_no, mutate)
        except sqlite3.Error:
            return {"error": "ticket_write_failed"}
        if updated is None:
            return {"cancelled": False, "reason": "ticket_not_open"}
        return {"cancelled": True, "ticket_no": ticket_no, "status": "已取消"}

    # --- 转人工 -------------------------------------------------------------
    def transfer_human(self, customer_id: str, reason: str = "", push_system: bool = True) -> dict:
        if not customer_id or customer_id not in self.agent.customers:
            return {"error": "customer_required"}
        agent = self.agent
        session = agent.session(customer_id)
        session["status"] = "human"
        session["handoff_reason"] = (reason or "客户要求人工")[:120]
        if push_system:
            agent.push_message(
                customer_id,
                "system",
                f"已转人工 · 原因：{session['handoff_reason']}（当前会话已暂停 AI 自动回复）",
            )
        else:
            agent.persist_session(customer_id)
        return {"ok": True, "status": "human", "service_hours": "人工在线 9:00-21:00"}

    # --- 统一调度（供 LLM function calling 使用） ---------------------------
    def call(self, name: str, args: dict, customer_id: str = "") -> dict:
        """Dispatch a tool call.

        `customer_id` is always taken from the trusted server-side session; any
        customer_id returned by the LLM inside `args` is ignored.
        """
        args = args or {}
        try:
            if name == "query_order":
                return self.query_order(args.get("order_no", ""), customer_id)
            if name == "search_knowledge":
                return self.search_knowledge(args.get("query", ""))
            if name == "create_ticket":
                return self.create_ticket(
                    customer_id,
                    args.get("issue", ""),
                    args.get("order_no", ""),
                    args.get("priority", "normal"),
                )
            if name == "transfer_human":
                return self.transfer_human(customer_id, args.get("reason", ""))
        except Exception as exc:  # 工具异常不能让整条链路崩掉
            return {"error": f"{type(exc).__name__}: {exc}"}
        return {"error": f"unknown tool: {name}"}


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "query_order",
            "description": "查询订单状态、部署进度、交付时间和负责人。优先用订单号；客户没给订单号时用 customer_id 查其最近一笔未完成订单。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_no": {"type": "string", "description": "订单号，形如 ZW20261115001"},
                    "customer_id": {"type": "string", "description": "客户 ID，例如 c1"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "检索企业知识库，回答产品功能、价格、接入渠道、部署周期、数据安全、发票、试用、售后政策等问题。返回条目 id、标题、正文和得分。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "检索关键词或客户原问题"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "创建售后工单，用于客户反馈的故障、答错、功能异常等问题。",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string"},
                    "order_no": {"type": "string"},
                    "issue": {"type": "string", "description": "问题摘要，用客户原话概括"},
                    "priority": {"type": "string", "enum": ["low", "normal", "high"]},
                },
                "required": ["customer_id", "issue"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transfer_human",
            "description": "转接人工客服。客户明确要求人工、投诉、退款争议、法律问题或 AI 无法解决时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string"},
                    "reason": {"type": "string", "description": "转接原因，包含客户诉求和已确认信息"},
                },
                "required": ["customer_id", "reason"],
            },
        },
    },
]
