"""Tools are the only source of truth for orders, tickets and handoff."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time

from .storage import now_str


def normalized_issue_text(issue: str) -> str:
    return re.sub(r"\s+", "", issue).strip("，。！？；,.!?;")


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
                {"title": item["title"], "content": item["content"], "score": score}
                for item, score in hits
            ],
        }

    # --- 创建售后工单 -------------------------------------------------------
    def create_ticket(self, customer_id: str, issue: str = "", order_no: str = "", priority: str = "normal") -> dict:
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
        # the same customer and order can absorb a repeat of the same description.
        issue_hash = hashlib.sha256(normalized_issue.encode("utf-8")).hexdigest()
        for ticket in reversed(agent.tickets):
            if (ticket["customer_id"] != customer_id or ticket["order_no"] != order_no
                    or ticket["status"] != "待受理"):
                continue
            saved_hash = ticket.get("issue_hash")
            # Legacy replies could truncate the issue at 40 characters before storing it.
            legacy_issue = ticket["issue"] if saved_hash is None and len(ticket["issue"]) < 40 else ""
            if saved_hash == issue_hash or normalized_issue_text(legacy_issue) == normalized_issue:
                return {"created": False, "existing": True, "ticket_no": ticket["ticket_no"]}
        seq = len(agent.tickets) + 1
        ticket_no = f"T{time.strftime('%Y%m%d')}{seq:03d}"
        ticket = {
            "ticket_no": ticket_no,
            "customer_id": customer_id,
            "order_no": order_no,
            "issue": issue[:80],
            "issue_hash": issue_hash,
            "priority": priority if priority in ("low", "normal", "high") else "normal",
            "status": "待受理",
            "created": now_str(),
        }
        try:
            agent.add_ticket(ticket)
        except sqlite3.Error:
            return {"error": "ticket_write_failed"}
        return {
            "created": True,
            "ticket_no": ticket_no,
            "priority": ticket["priority"],
            "sla": {"high": "30 分钟", "normal": "2 小时", "low": "1 个工作日"}[ticket["priority"]],
        }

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
            "description": "检索企业知识库，回答产品功能、价格、接入渠道、部署周期、数据安全、发票、试用、售后政策等问题。",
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
