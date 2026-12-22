"""CustomerServiceAgent orchestration (safety, routing, tools, replies)."""

from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from pathlib import Path

from .action_policy import EXPLICIT_UPDATE, ORDER_ID, TICKET_ID, action_for
from .knowledge import KnowledgeBase
from .paths import BASE_DIR, DEFAULT_CONFIG_PATH, DEFAULT_DATA_DIR, DEFAULT_SKILLS_DIR
from .remote_llm import chat_completion
from .routing import RuleRouter, detect_intent
from .skills import Skill, SkillRegistry
from .storage import SqliteStore, load_json, now_str
from .tools import ToolBox
from .triage import NEW_TICKET_HINT, SUPPLEMENT, TRIAL_DEADLINE, TriageRouter, make_triage


def _issue_text(text: str, resume: bool = False) -> str:
    issue = re.sub(r"^(?:你好|您好|在吗)[，,。．. ]*", "", text)
    if resume:
        stripped = re.sub(
            r"^(?:刚才|刚刚|之前)?的?(?:那个|这个)?的?(?:报修|工单|问题)[，,。：: ]*",
            "",
            issue,
        )
        if stripped:
            issue = stripped
    return issue


def _load_dotenv(env_file: Path) -> None:
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class CustomerServiceAgent:
    def __init__(
        self,
        config_path: Path | None = None,
        data_dir: Path | None = None,
        store=None,
        router=None,
        tenant_id: str = "t1",
    ):
        _load_dotenv(BASE_DIR / ".env")
        self.tenant_id = tenant_id
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.config = load_json(Path(config_path) if config_path else DEFAULT_CONFIG_PATH, {})
        kb_cfg = self.config.get("knowledge") or {}
        kb_mode = os.environ.get("AICS_KB_RETRIEVAL") or kb_cfg.get("retrieval", "hybrid")
        self.kb = KnowledgeBase.load(self.data_dir / "knowledge.json", mode=kb_mode)
        self.customers = {
            c["id"]: c
            for c in load_json(self.data_dir / "customers.json", [])
            if c.get("tenant_id", "t1") == tenant_id
        }
        self.orders = [
            o
            for o in load_json(self.data_dir / "orders.json", [])
            if o.get("tenant_id", "t1") == tenant_id
        ]
        self.skills = SkillRegistry.load(DEFAULT_SKILLS_DIR)
        self.tools = ToolBox(self)
        self.store = store or SqliteStore(self.data_dir / "state.db")
        self.sessions = self.store.load_sessions(self.tenant_id)
        self.tickets = self.store.load_tickets(self.tenant_id)
        self._rate: dict[str, deque] = {}
        self._seq = 0
        self.router = router or self._build_router()

    def _build_router(self):
        cfg = self.config.get("router") or {}
        kind = os.environ.get("AICS_ROUTER") or cfg.get("type", "rules")
        handoff_keywords = (self.config.get("safety") or {}).get("handoff_keywords", ())
        if kind == "rules":
            return RuleRouter(self.skills, handoff_keywords=handoff_keywords)
        model_dir = cfg.get("model_dir") or os.environ.get("MODEL_DIR") or r"G:/AI/models/Qwen3-1.7B-base"
        if kind in ("triage", "triage_v5", "triage_semantic"):
            return make_triage(kind, self.skills, handoff_keywords, model_dir, cfg.get("adapter_dir"))
        if kind == "local_llm":
            from .local_router import LocalModelRouter

            return LocalModelRouter(
                model_dir=model_dir,
                fallback_router=RuleRouter(self.skills, handoff_keywords=handoff_keywords),
            )
        raise ValueError(f"unsupported router type: {kind}")

    # ---------------- 配置 ---------------- #
    @property
    def llm_key(self) -> str:
        return os.environ.get(self.config["llm"]["api_key_env"], "").strip()

    def runtime(self) -> dict:
        mode = self.config.get("mode", "auto")
        use_llm = mode in ("auto", "llm") and bool(self.llm_key)
        return {
            "mode": "LLM" if use_llm else "离线规则",
            "llm_enabled": use_llm,
            "model": self.config["llm"]["model"] if use_llm else "rule-engine",
            "router": getattr(self.router, "name", "rules"),
            "knowledge_retrieval": self.kb.mode,
            "tenant_id": self.tenant_id,
            "agent_name": self.config["agent"]["name"],
            "company": self.config["agent"]["company"],
            "skills": [s.to_dict() for s in self.skills.skills],
        }

    # ---------------- 会话 ---------------- #
    def session(self, customer_id: str) -> dict:
        if customer_id not in self.sessions:
            self.sessions[customer_id] = {
                "customer_id": customer_id,
                "status": "ai",
                "messages": [],
                "last_order_no": "",
                "handoff_reason": "",
                "created": now_str(),
            }
        return self.sessions[customer_id]

    def persist_session(self, customer_id: str) -> None:
        self.store.save_session(self.tenant_id, self.session(customer_id))

    def _next_id(self) -> str:
        self._seq += 1
        return f"m{int(time.time() * 1000)}{self._seq}"

    def push_message(self, customer_id: str, role: str, text: str, **extra) -> dict:
        session = self.session(customer_id)
        message = {
            "id": self._next_id(),
            "role": role,          # customer / agent / human / system
            "text": text,
            "time": time.strftime("%H:%M"),
            "ts": now_str(),
        }
        message.update(extra)
        session["messages"].append(message)
        self.persist_session(customer_id)
        return message

    def reset(self, customer_id: str) -> dict:
        self.sessions.pop(customer_id, None)
        self.store.delete_session(self.tenant_id, customer_id)
        self._rate.pop(customer_id, None)
        return self.state(customer_id)

    def add_ticket(self, ticket: dict) -> None:
        self.store.add_ticket(self.tenant_id, ticket)
        self.tickets.append(ticket)

    def update_ticket(self, ticket_no: str, mutate):
        updated = self.store.update_ticket(self.tenant_id, ticket_no, mutate)
        if updated is not None:
            for index, ticket in enumerate(self.tickets):
                if ticket.get("ticket_no") == ticket_no:
                    self.tickets[index] = updated
                    break
        return updated

    def _repair(self, session: dict) -> dict:
        repair = session.get("repair")
        if isinstance(repair, dict) and repair.get("state"):
            return repair
        if session.get("ticket_creation_cancelled"):
            return {
                "state": "cancelled",
                "issue": "",
                "order_no": "",
                "ticket_no": "",
                "updated": now_str(),
            }
        return {}

    def _set_repair(self, customer_id: str, state: str, *, issue: str = "",
                    order_no: str = "", ticket_no: str = "") -> dict:
        session = self.session(customer_id)
        session.pop("ticket_creation_cancelled", None)
        repair = {
            "state": state,
            "issue": issue,
            "order_no": order_no,
            "ticket_no": ticket_no,
            "updated": now_str(),
        }
        session["repair"] = repair
        self.persist_session(customer_id)
        return repair

    def _open_ticket(self, customer_id: str, repair: dict) -> dict | None:
        ticket_no = (repair or {}).get("ticket_no") or ""
        if not ticket_no:
            return None
        for ticket in reversed(self.tickets):
            if (ticket.get("ticket_no") == ticket_no
                    and ticket.get("customer_id") == customer_id
                    and ticket.get("status") == "待受理"):
                return ticket
        return None

    def _verified_ticket(self, customer_id, number, status, order_no):
        return next((t for t in self.store.load_tickets(self.tenant_id)
                     if t["ticket_no"] == number and t["customer_id"] == customer_id
                     and t["status"] == status and t["order_no"] == order_no), None)

    def _handoff(self, customer_id, reason, push_system=True):
        result = self.tools.transfer_human(customer_id, reason, push_system=push_system)
        stored = self.store.load_sessions(self.tenant_id).get(customer_id, {})
        return result.get("ok") and stored.get("status") == "human"

    @staticmethod
    def _explicit_order(text: str) -> str:
        match = re.search(r"[A-Za-z]{2}\d{9,}", text or "")
        return match.group(0).upper() if match else ""

    @staticmethod
    def _repair_order(session: dict, repair: dict, explicit_order: str) -> str:
        if explicit_order:
            return explicit_order
        if repair:
            order_no = repair.get("order_no", "")
            if order_no or repair.get("state") in ("pending", "submitted"):
                return order_no
        return session.get("last_order_no", "")

    def state(self, customer_id: str) -> dict:
        customer = self.customers.get(customer_id, {"id": customer_id, "name": "客户"})
        session = self.session(customer_id)
        summary = []
        for cid, s in self.sessions.items():
            info = self.customers.get(cid, {})
            last = s["messages"][-1] if s["messages"] else None
            summary.append({
                "id": cid,
                "name": info.get("name", cid),
                "company": info.get("company", ""),
                "title": info.get("title", ""),
                "avatar": info.get("avatar", "客"),
                "color": info.get("color", "#8b8f96"),
                "tag": info.get("tag", ""),
                "status": s["status"],
                "last_message": (last["text"] if last else "还没有对话"),
                "last_time": (last["time"] if last else ""),
                "unread": 0,
            })
        # 没有对话的客户也列出来，方便演示时切换
        for cid, info in self.customers.items():
            if cid not in self.sessions:
                summary.append({**info, "status": "ai", "last_message": "还没有对话", "last_time": "", "unread": 0})
        summary.sort(key=lambda x: list(self.customers).index(x["id"]) if x["id"] in self.customers else 99)
        return {
            "customer": customer,
            "session": session,
            "customers": summary,
            "orders": [o for o in self.orders if o["customer_id"] == customer_id],
            "runtime": self.runtime(),
        }

    # ---------------- 安全策略 ---------------- #
    def _rate_limited(self, customer_id: str) -> bool:
        limit = int(self.config["safety"]["rate_limit_per_minute"])
        now = time.time()
        queue = self._rate.setdefault(customer_id, deque())
        while queue and now - queue[0] > 60:
            queue.popleft()
        if len(queue) >= limit:
            return True
        queue.append(now)
        return False

    def _hit_handoff_keyword(self, text: str) -> str:
        if isinstance(self.router, TriageRouter):
            return self.router.priority_handoff(text)
        for keyword in self.config["safety"]["handoff_keywords"]:
            if keyword in text:
                return keyword
        return ""

    # ---------------- 主入口 ---------------- #
    def handle(self, customer_id: str, text: str) -> dict:
        text = (text or "").strip()
        started = time.time()
        session = self.session(customer_id)
        trace: list[dict] = []

        if not text:
            return {"silent": True}

        # 无论谁接待，客户消息都要落库
        self.push_message(customer_id, "customer", text)

        # 人工接管期间，AI 不抢话
        if session["status"] == "human":
            return {"silent": True, "reason": "human_takeover"}

        triage = isinstance(self.router, TriageRouter)
        action = action_for(text)
        handoff_keyword = "" if action.hold else self._hit_handoff_keyword(text)
        declined_ticket = triage and self.router.declines_ticket(text)
        cancel_intent = declined_ticket or action.cancel
        intent, confidence = detect_intent(text)
        if not triage:
            trace.append({"step": "意图识别", "detail": f"{intent}（置信度 {confidence:.0%}）"})

        # 1) 明确要人工，直接转
        if handoff_keyword:
            intent = "转人工"
            trace.append({"step": "安全策略", "detail": f"识别到升级诉求「{handoff_keyword}」"})
            trace.append({"step": "Skill 路由", "detail": "直接转接 → human-handoff"})
            trace.append({"step": "工具调用", "detail": "transfer_human"})
            reason = f"客户提到「{handoff_keyword}」，诉求：{text[:40]}"
            if not self._handoff(customer_id, reason, push_system=False):
                self._finish(customer_id, "未能确认转接成功，请稍后重试。", trace, "规则", started, intent)
                return {"ok": True}
            reply = ("好的，这次我直接帮您转人工同事，请稍等。人工在线时间是 9:00-21:00，"
                     "紧急故障可以拨打技术支持电话。")
            self._finish(customer_id, reply, trace, "规则", started, intent)
            self.push_message(customer_id, "system", f"已转人工 · 原因：{reason}（AI 已暂停自动回复）")
            return {"ok": True}

        # 2) 频率限制
        if self._rate_limited(customer_id):
            trace.append({"step": "安全策略", "detail": "触发频率限制"})
            self._finish(customer_id, "您消息发得有点快，我缓一下，马上逐条回复～", trace, "规则", started, intent)
            return {"ok": True}

        if action.hold:
            trace.append({"step": "安全策略", "detail": "未获明确操作指令，保持工单与会话状态"})
            self._finish(customer_id, action.hold, trace, "规则", started, "操作确认")
            return {"ok": True}

        # 3) 售后取消/跨轮撤销：取消当前任务时不回溯其他报修
        if cancel_intent:
            repair = self._repair(session)
            open_ticket = None
            if action.cancel:
                # Check committed state even when another agent has updated the same SQLite DB.
                queue = [t for t in self.store.load_tickets(self.tenant_id)
                         if t["customer_id"] == customer_id and t["status"] == "待受理"]
                numbers = {n.upper() for n in TICKET_ID.findall(text)}
                orders = {n.upper() for n in ORDER_ID.findall(text)}
                if repair.get("state") != "pending":
                    candidates = [t for t in queue
                                  if (not numbers or numbers == {t["ticket_no"]})
                                  and (not orders or orders == {t["order_no"]})]
                    if not numbers and not orders and re.search(r"刚|这张|这个|最近|最后一张", text):
                        candidates = [t for t in candidates if t["ticket_no"] == repair.get("ticket_no")]
                    if len(candidates) == 1 and (numbers or orders or not repair
                                                or candidates[0]["ticket_no"] == repair.get("ticket_no")):
                        open_ticket = candidates[0]
                if open_ticket is None and (repair.get("state") != "pending" or numbers
                                            or (orders and orders != {repair.get("order_no")})):
                    self._finish(customer_id, "未能唯一确认待受理工单，本次未更改。请核对并提供工单号。",
                                 trace, "规则", started, intent)
                    return {"ok": True}
            if open_ticket is not None:
                result = self.tools.cancel_ticket(customer_id, open_ticket["ticket_no"])
                if result.get("cancelled") and self._verified_ticket(
                    customer_id, open_ticket["ticket_no"], "已取消", open_ticket["order_no"]
                ):
                    trace.append({"step": "售后状态", "detail": f"跨轮撤销工单 {open_ticket['ticket_no']}"})
                    self._set_repair(
                        customer_id, "cancelled",
                        issue=open_ticket.get("issue", ""),
                        order_no=open_ticket.get("order_no", ""),
                        ticket_no=open_ticket["ticket_no"],
                    )
                    reply = f"已将工单 {open_ticket['ticket_no']} 撤销，不再跟进。如果还需要处理，请重新告诉我。"
                else:
                    trace.append({"step": "售后状态", "detail": f"工单 {open_ticket['ticket_no']} 撤销失败"})
                    reply = f"工单 {open_ticket['ticket_no']} 当前无法自动撤销，请稍后重试或转人工处理。"
                self._finish(customer_id, reply, trace, "规则", started, intent)
                return {"ok": True}
            if repair.get("state") != "submitted":
                self._set_repair(customer_id, "cancelled", issue=repair.get("issue", ""),
                                 order_no=repair.get("order_no", ""))
            if action.cancel:
                self._finish(customer_id, "已取消本次待补充的报修，不创建工单。", trace, "规则", started, intent)
                return {"ok": True}

        # 4) Skill 路由（含上下文追问补全）
        context = {"last_order_no": session.get("last_order_no", "")}
        if triage:
            repair = self._repair(session)
            context["last_order_trial"] = any(
                o["customer_id"] == customer_id and o["order_no"] == context["last_order_no"]
                and "试用" in o["product"] for o in self.orders
            )
            # 仅传递已确认的任务状态。客户、订单归属和可写工单仍由服务端核实。
            if repair.get("state") == "pending" or self._open_ticket(customer_id, repair):
                context["repair_state"] = repair["state"]
            explicit_update = EXPLICIT_UPDATE.search(re.sub(r"\s+", "", text))
            if explicit_update and (context.get("repair_state") != "submitted" or NEW_TICKET_HINT.search(text)):
                self._finish(customer_id, "未能确认需要补充的工单，本次未更改。请核对工单号。",
                             trace, "规则", started, intent)
                return {"ok": True}
            if (explicit_update and not TICKET_ID.search(text)
                    and not re.search(r"刚才|刚刚|这张|当前|最近|最后一张", text)
                    and sum(t["customer_id"] == customer_id and t["status"] == "待受理"
                            for t in self.store.load_tickets(self.tenant_id)) > 1):
                self._finish(customer_id, "有多张待受理工单，本次未更改。请说明要补充的工单号。",
                             trace, "规则", started, intent)
                return {"ok": True}
        # 仅在服务层处理混合路由的模型故障。评测直接调用路由器，保留原始错误供复核。
        try:
            decision = self.router.route(text, context)
        except (RuntimeError, OSError, ImportError, ValueError) as exc:
            if not triage or self.router.model is None:
                raise
            trace.append({"step": "降级", "detail": f"模型不可用（{type(exc).__name__}），使用离线分诊"})
            decision = self.router.rule_fallback(text, context)
        if triage and decision.error:
            trace.append({"step": "降级", "detail": "模型输出无效，使用离线分诊"})
            decision = self.router.rule_fallback(text, context)
        skill = self.skills.get(decision.skill) if decision.skill else None
        if triage:
            intent = skill.title if skill else ("打招呼" if intent == "打招呼" else "一般咨询")
        if decision.note:
            trace.append({"step": "Skill 路由", "detail": decision.note})
        elif decision.source == "rules":
            trace.append({
                "step": "Skill 路由",
                "detail": f"{skill.name}（{skill.title}）· 得分 {decision.score:.1f}" if skill else "未命中，按通用咨询处理",
            })
        else:
            trace.append({
                "step": "Skill 路由",
                "detail": f"{skill.name}（{skill.title}）· {decision.source}" if skill else f"无匹配技能（{decision.source}），按通用咨询处理",
            })
        if decision.error:
            trace.append({"step": "路由异常", "detail": decision.error})
        if skill and skill.name == "human-handoff" and decision.source != "rules":
            self._finish(customer_id, "您需要转人工吗？确认后请说“现在帮我转人工”。",
                         trace, "规则", started, intent)
            return {"ok": True}
        if skill and skill.name == "human-handoff":
            trace.append({"step": "工具调用", "detail": "transfer_human"})
            reason = f"客户要求人工：{text[:40]}"
            if not self._handoff(customer_id, reason, push_system=False):
                self._finish(customer_id, "未能确认转接成功，请稍后重试。", trace, "规则", started, intent)
                return {"ok": True}
            self._finish(customer_id, "已经帮您转接人工客服，同事会带着我们刚才的聊天记录接手，不用重复描述。",
                         trace, "规则", started, intent)
            self.push_message(customer_id, "system", f"已转人工 · 原因：{reason}（AI 已暂停自动回复）")
            return {"ok": True}

        # 分诊模式统一由服务端处理售后写入和结果确认。
        if triage and skill and skill.name == "after-sales":
            repair = self._repair(session)
            explicit_order = self._explicit_order(text)
            if len(set(ORDER_ID.findall(text.upper()))) > 1:
                self._finish(customer_id, "有多个订单号，本次未更改工单。请确认要处理哪一笔。",
                             trace, "规则", started, intent)
                return {"ok": True}
            if not declined_ticket and self.router.requests_ticket(text) and repair.get("state") == "cancelled":
                repair = self._set_repair(
                    customer_id, "pending",
                    issue=repair.get("issue", ""),
                    order_no=repair.get("order_no", "") or session.get("last_order_no", ""),
                )
            if repair.get("state") == "cancelled":
                trace.append({"step": "售后状态", "detail": "客户已取消报修"})
                reply = "好的，我先不创建工单。需要重新报修时，请告诉我。"
            else:
                open_ticket = self._open_ticket(customer_id, repair)
                updating = (explicit_update or SUPPLEMENT.search(text)) and not NEW_TICKET_HINT.search(text)
                supplement = (
                    repair.get("state") == "submitted"
                    and open_ticket is not None
                    and not decision.need_clarify
                    and updating
                    and (not explicit_order or explicit_order == open_ticket.get("order_no", ""))
                )
                if (updating
                        and ((TICKET_ID.search(text) and set(TICKET_ID.findall(text.upper()))
                                 != {repair.get("ticket_no")})
                             or (open_ticket and explicit_order and explicit_order != open_ticket.get("order_no"))
                             or (repair.get("state") == "submitted" and not supplement))):
                    self._finish(customer_id, "单号与当前工单不一致，本次未更改。请核对需要补充的工单号。",
                                 trace, "规则", started, intent)
                    return {"ok": True}
                if supplement:
                    result = self.tools.append_ticket_update(customer_id, open_ticket["ticket_no"], text)
                    verified = self._verified_ticket(customer_id, open_ticket["ticket_no"], "待受理",
                                                     open_ticket["order_no"])
                    if (result.get("ok") and verified and result.get("updates") == len(verified.get("updates", []))
                            and verified.get("updates")
                            and (not result.get("added") or verified["updates"][-1]["text"] == text[:200])):
                        trace.append({"step": "售后状态", "detail": f"补充已有工单 {open_ticket['ticket_no']}"})
                        if result.get("added"):
                            reply = f"好的，已把补充信息追加到工单 {open_ticket['ticket_no']}，技术同事会一起查看。"
                        else:
                            reply = f"这条补充信息已经在工单 {open_ticket['ticket_no']} 里了，技术同事会一起查看。"
                        self._set_repair(
                            customer_id, "submitted",
                            issue=repair.get("issue", open_ticket.get("issue", "")),
                            order_no=repair.get("order_no", open_ticket.get("order_no", "")),
                            ticket_no=open_ticket["ticket_no"],
                        )
                    else:
                        trace.append({
                            "step": "售后状态",
                            "detail": f"补充工单失败（{result.get('error') or result.get('reason')}）",
                        })
                        reply = "补充信息暂时没有写入工单，请稍后重试。"
                elif decision.need_clarify:
                    if repair.get("state") == "pending":
                        pending_issue = repair.get("issue", "") or text
                        pending_order = explicit_order or repair.get("order_no", "")
                    else:
                        pending_issue = text
                        pending_order = (explicit_order or repair.get("order_no", "")
                                         or session.get("last_order_no", ""))
                    self._set_repair(customer_id, "pending", issue=pending_issue, order_no=pending_order)
                    trace.append({"step": "补充信息", "detail": "待补充 · 缺少问题描述，暂未建单"})
                    reply = "请问您在哪个页面、做什么操作时遇到了问题？有报错提示的话，请把提示内容发给我。"
                else:
                    order_no = self._repair_order(session, repair, explicit_order)
                    if repair.get("state") == "pending":
                        trace.append({"step": "售后状态",
                                      "detail": f"继续待补充的报修（订单 {order_no or '未关联'}）"})
                    reply = self._skill_after_sales(customer_id, text, trace, order_no=order_no, repair=repair)
            self._finish(customer_id, reply, trace, "规则", started, intent)
            return {"ok": True}
        if cancel_intent and not skill:
            self._finish(customer_id, "好的，我先不创建工单。您希望我帮您查哪些信息？", trace, "规则", started, intent)
            return {"ok": True}
        if triage and not skill and self.router.is_identity_question(text):
            reply = f"我是{self.config['agent']['company']}的 AI 客服助手，可以帮您查订单、了解产品或登记故障。"
            self._finish(customer_id, reply, trace, "规则", started, intent)
            return {"ok": True}

        # 语义模型只提供候选。资料缺失时追问，不能自行转接或召回外部回复模型。
        if decision.source == "semantic" and skill and skill.name == "product-consult":
            reply = self._skill_product_consult(customer_id, text, trace, allow_handoff=False)
            self._finish(customer_id, reply, trace, "规则", started, intent)
            return {"ok": True}

        # 4) 生成回复：LLM 优先，失败降级到离线引擎
        reply, engine = self._llm_reply(customer_id, text, skill, trace)
        if reply is None:
            reply, engine = self._offline_reply(customer_id, text, skill, intent, trace)

        self._finish(customer_id, reply, trace, engine, started, intent)
        return {"ok": True}

    def _finish(self, customer_id: str, reply: str, trace: list[dict],
                engine: str, started: float, intent: str) -> None:
        latency = int((time.time() - started) * 1000)
        trace.append({"step": "生成回复", "detail": f"{engine} 引擎 · {len(reply)} 字 · {latency} ms"})
        self.push_message(customer_id, "agent", reply, trace=trace, engine=engine, intent=intent)
        session = self.session(customer_id)
        session["updated"] = now_str()
        self.persist_session(customer_id)

    # ---------------- 离线引擎 ---------------- #
    def _offline_reply(self, customer_id: str, text: str, skill: Skill | None,
                       intent: str, trace: list[dict]) -> tuple[str, str]:
        if intent == "打招呼" and not skill:
            company = self.config["agent"]["company"]
            name = self.config["agent"]["name"]
            return (f"您好，我是{company}的 AI 助手{name}～ 您可以直接问我订单进度、产品价格、"
                    f"售后问题，也可以说“转人工”找同事。"), "规则"

        if skill is None:
            return self._general_reply(customer_id, text, trace), "规则"

        handler = getattr(self, f"_skill_{skill.name.replace('-', '_')}", None)
        if handler is None:
            return self._general_reply(customer_id, text, trace), "规则"
        return handler(customer_id, text, trace), "规则"

    def _skill_order_query(self, customer_id: str, text: str, trace: list[dict]) -> str:
        order_no = ""
        match = re.search(r"[A-Za-z]{2}\d{9,}", text)
        if match:
            order_no = match.group(0).upper()
        elif (isinstance(self.router, TriageRouter)
              and (self.router.followup.search(text) or TRIAL_DEADLINE.search(text))
              and not re.search(r"其他|别的|所有|全部|另[一外]", text)):
            order_no = self.session(customer_id).get("last_order_no") or ""
        trace.append({"step": "工具调用", "detail": f"query_order(order_no={order_no or '-'}, customer_id={customer_id})"})

        result = self.tools.query_order(order_no=order_no, customer_id=customer_id)
        if not result.get("found"):
            if result.get("reason") == "order_not_belong_to_customer":
                trace.append({"step": "权限校验", "detail": f"{order_no} 不属于当前客户，已拒绝返回订单详情"})
                return (f"这笔订单不在您当前的账号名下，我这边看不到详情。"
                        f"如果是用其他账号下单的，麻烦用下单账号来问，或者我帮您转人工核对。")
            if result.get("reason") == "order_no_not_exist":
                return (f"系统里没查到订单 {order_no}，您方便核对一下单号吗？"
                        f"如果是别的账号下的单，也可以告诉我公司名称，我帮您查。")
            return "我这边需要订单号才能查到具体进度，您方便发一下吗？（形如 ZW20261115001）"

        order = result["order"]
        session = self.session(customer_id)
        same_order = session.get("last_order_no") == order["order_no"]
        session["last_order_no"] = order["order_no"]
        self.persist_session(customer_id)
        trace.append({"step": "工具返回", "detail": f"{order['order_no']} · {order['status']} · {order['progress']}%"})

        # 上一轮已经报过同一笔订单，这轮做追问式短答，避免复读
        told_before = any(m["role"] == "agent" and order["order_no"] in m["text"]
                          for m in session["messages"][-4:])
        if same_order and told_before and order["progress"] < 100:
            trace.append({"step": "上下文", "detail": "识别为对上一轮订单的追问，切换为短答"})
            return f"订单 {order['order_no']}，{order['eta']}。目前进度 {order['progress']}%，{order['owner']}在跟进，有节点变化我第一时间同步您。"

        if order["progress"] >= 100:
            return (f"订单 {order['order_no']}（{order['product']}）{order['status']}，进度 {order['progress']}%。"
                    f"{order['eta']}，由{order['owner']}负责。"
                    f"使用中如果遇到问题，随时跟我说，我帮您开工单。")

        reply = (f"您的订单 {order['order_no']}（{order['product']}）目前是「{order['status']}」，"
                 f"进度 {order['progress']}%。{order['eta']}，由{order['owner']}负责跟进。")
        others = result.get("other_orders") or []
        if others:
            reply += f"另外您名下还有一笔 {others[0]} 在处理中，需要一起看吗？"
        return reply

    def _skill_after_sales(self, customer_id: str, text: str, trace: list[dict],
                           order_no: str | None = None, repair: dict | None = None) -> str:
        urgency_words = ["全部", "用不了", "打不开", "崩溃", "无法", "瘫痪", "所有"]
        priority = "high" if any(w in text for w in urgency_words) else "normal"

        session = self.session(customer_id)
        repair = self._repair(session) if repair is None else repair
        if order_no is None:
            order_no = self._repair_order(session, repair, self._explicit_order(text))
        issue = _issue_text(text, resume=repair.get("state") == "pending")
        trace.append({"step": "工具调用",
                      "detail": f"create_ticket(customer_id={customer_id}, priority={priority})"})
        ticket = self.tools.create_ticket(
            customer_id, issue=issue, order_no=order_no, priority=priority,
            active_ticket_no=repair.get("ticket_no", ""), separate=bool(NEW_TICKET_HINT.search(text)),
        )
        if (ticket.get("created") or ticket.get("existing")) and not self._verified_ticket(
            customer_id, ticket.get("ticket_no"), "待受理", order_no
        ):
            trace.append({"step": "工具返回", "detail": "工单落库校验未通过"})
            return "暂时无法确认工单是否登记成功，请稍后核对。"
        if ticket.get("existing"):
            trace.append({"step": "工具返回", "detail": f"复用工单 {ticket['ticket_no']}"})
            self._set_repair(customer_id, "submitted", issue=issue, order_no=order_no,
                             ticket_no=ticket["ticket_no"])
            return f"这个问题已有工单 {ticket['ticket_no']}，会继续由技术同事跟进。"
        if not ticket.get("created"):
            trace.append({"step": "工具返回", "detail": f"工单未创建（{ticket.get('error', 'unknown')}）"})
            self._set_repair(customer_id, "pending", issue=issue, order_no=order_no)
            if ticket.get("error") in {"order_not_belong_to_customer", "order_no_not_exist"}:
                return "无法关联该订单，未创建工单。请核对单号，或不带单号重新描述故障。"
            return "暂时未创建工单，请稍后重试，也可以请人工客服帮您登记。"

        trace.append({"step": "工具返回", "detail": f"工单 {ticket['ticket_no']} 创建成功，SLA {ticket['sla']}"})
        self._set_repair(customer_id, "submitted", issue=issue, order_no=order_no,
                         ticket_no=ticket["ticket_no"])
        return (f"已经帮您登记工单 {ticket['ticket_no']}，问题记录为「{issue[:80]}」，"
                f"优先级{'高' if priority == 'high' else '普通'}。技术同事会在 {ticket['sla']} 内联系您，"
                f"工单进度我这边也能随时帮您查。")

    def _skill_product_consult(self, customer_id: str, text: str, trace: list[dict], *, allow_handoff=True) -> str:
        trace.append({"step": "工具调用", "detail": f"search_knowledge(query={text[:20]})"})
        result = self.tools.search_knowledge(text)
        if not result["found"]:
            if not allow_handoff:
                trace.append({"step": "语义分诊", "detail": "无可靠依据，先确认需求"})
                return "还没有查到可靠依据，请补充一下产品或版本信息。需要转人工时请明确告诉我。"
            if isinstance(self.router, TriageRouter) and self.router.declines_handoff(text):
                trace.append({"step": "兜底策略", "detail": "未命中资料，尊重客户转接偏好"})
                return "暂时没有查到可靠资料，我先不转人工。能补充一下您咨询的产品或版本吗？"
            trace.append({"step": "兜底策略", "detail": "知识库未命中"})
            if not self._handoff(customer_id, f"知识库未覆盖的问题：{text[:40]}"):
                return "资料暂时没有准确答案，未能确认转接成功，请稍后重试。"
            return "这个问题我手头资料里没有准确答案，为了避免说错，我已经转给方案同事了，他会尽快联系您。"

        top = result["results"][0]
        trace.append({
            "step": "知识库命中",
            "detail": f"{top['id']} · {top['title']}（{top['score']}）",
        })
        reply = f"{top['content']}（依据：{top['title']}）"
        if top["title"] == "价格与收费方式":
            reply += " 您这边大概多少咨询量？我帮您对一下更合适的套餐。"
        elif top["title"] == "试用与 POC":
            reply += " 需要我帮您约一个 POC 排期吗？"
        return reply

    def _skill_human_handoff(self, customer_id: str, text: str, trace: list[dict]) -> str:
        trace.append({"step": "工具调用", "detail": "transfer_human"})
        self.tools.transfer_human(customer_id, f"客户要求人工：{text[:40]}")
        return "好的，已经为您转接人工客服，同事会带着我们刚才的聊天记录接手，您不用重复描述。"

    def _general_reply(self, customer_id: str, text: str, trace: list[dict]) -> str:
        trace.append({"step": "工具调用", "detail": "search_knowledge（通用兜底）"})
        result = self.tools.search_knowledge(text)
        if result["found"]:
            top = result["results"][0]
            trace.append({
                "step": "知识库命中",
                "detail": f"{top['id']} · {top['title']}（{top['score']}）",
            })
            return f"{top['content']}（依据：{top['title']}）"

        if isinstance(self.router, TriageRouter):
            trace.append({"step": "兜底策略", "detail": "未识别业务诉求，保留当前会话"})
            return "我可以帮您查询订单、解答产品问题或登记售后。如需人工协助，请告诉我。"
        trace.append({"step": "兜底策略", "detail": "无命中，转人工并保留上下文"})
        if not self._handoff(customer_id, f"AI 无法回答的问题：{text[:40]}"):
            return "未能确认转接成功，请稍后重试。"
        return ("这个问题我暂时没有准确答案，已经帮您转给人工同事，"
                "他可以看到我们前面的聊天记录。人工在线时间 9:00-21:00。")

    # ---------------- LLM 引擎 ---------------- #
    def _system_prompt(self, customer_id: str, skill: Skill | None) -> str:
        customer = self.customers.get(customer_id, {})
        orders = [o for o in self.orders if o["customer_id"] == customer_id]
        order_lines = "\n".join(
            f"- {o['order_no']}｜{o['product']}｜{o['status']}｜进度 {o['progress']}%｜{o['eta']}｜{o['owner']}"
            for o in orders
        ) or "- 该客户名下暂无订单"

        if skill:
            skill_block = f"\n【本轮命中的 Skill：{skill.name}（{skill.title}）】\n{skill.body}\n"
        else:
            skill_block = "\n【本轮未命中专用 Skill，按通用咨询处理，必要时调用 search_knowledge】\n"

        all_skills = "；".join(f"{s.name}={s.title}" for s in self.skills.skills)

        return f"""你是{self.config['agent']['company']}的 AI 客服助手{self.config['agent']['name']}，
服务对象是已成交或在洽谈中的企业客户。今天是 {time.strftime('%Y-%m-%d')}。

【当前客户】
{customer.get('name', '客户')}｜{customer.get('company', '')}｜{customer.get('title', '')}
名下订单：
{order_lines}

【可用 Skills 总表】
{all_skills}
{skill_block}
【工作规则】
1. 涉及订单状态、进度、工单号的事实，必须先调用工具，禁止凭记忆回答。
2. 回答口语化、3 句话以内、不要用 markdown 列表和标题。
3. 工具和知识库都没有的信息，直接说需要人工同事确认，不要编造。
4. 客户明确要求人工、投诉、申请退款或提出法律争议时调用 transfer_human。不要因被否定的请求或退款政策咨询自动转人工。
5. 一次只回答一个问题，结尾最多带一个推进性问题。
6. 使用知识库回答时以 search_knowledge 返回的正文为准，结尾注明「依据：条目标题」；未命中时说明资料不足并按流程转人工。"""

    def _llm_reply(self, customer_id: str, text: str, skill: Skill | None,
                   trace: list[dict]) -> tuple[str | None, str]:
        llm = self.config["llm"]
        api_key = self.llm_key
        if self.config.get("mode", "auto") not in ("auto", "llm") or not api_key:
            return None, "离线规则"

        session = self.session(customer_id)
        history = session["messages"][-int(self.config["agent"]["history_in_prompt"]):-1]
        messages: list[dict] = [{"role": "system", "content": self._system_prompt(customer_id, skill)}]
        for message in history:
            if message["role"] == "customer":
                messages.append({"role": "user", "content": message["text"]})
            elif message["role"] in ("agent", "human"):
                messages.append({"role": "assistant", "content": message["text"]})
        messages.append({"role": "user", "content": text})

        blocked_write = False
        for _ in range(int(self.config["agent"]["max_tool_rounds"])):
            data = chat_completion(self.config, messages, api_key)
            if data is None:
                trace.append({"step": "降级", "detail": "大模型调用失败，切换离线引擎"})
                return None, "离线规则"
            message = data["choices"][0]["message"]
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                if blocked_write:
                    return "本次未执行操作。如需办理业务，请明确说明具体请求。", "规则"
                content = (message.get("content") or "").strip()
                trace.append({"step": "大模型生成", "detail": f"{llm['model']} · {len(content)} 字"})
                return content or None, "LLM"

            messages.append(message)
            for call in tool_calls:
                name = call["function"]["name"]
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                trace.append({"step": "工具调用", "detail": f"{name}({json.dumps(args, ensure_ascii=False)})"})
                # 回复模型可以独立提出工具调用，执行前须再次核对客户是否拒绝该动作。
                # 客户身份始终取自服务端会话，忽略模型参数中给出的身份。
                if name in {"transfer_human", "create_ticket", "cancel_ticket", "append_ticket_update"}:
                    blocked_write = True
                if (name == "transfer_human" and isinstance(self.router, TriageRouter)
                        and self.router.declines_handoff(text)):
                    result = {"ok": False, "reason": "customer_declined_handoff"}
                elif name == "create_ticket" and isinstance(self.router, TriageRouter):
                    reason = ("customer_declined_ticket" if self._repair(session).get("state") == "cancelled"
                              else "ticket_requires_after_sales_flow")
                    result = {"ok": False, "reason": reason}
                elif name in {"transfer_human", "create_ticket", "cancel_ticket", "append_ticket_update"}:
                    result = {"ok": False, "reason": "requires_verified_service_action"}
                else:
                    result = self.tools.call(name, args, customer_id=customer_id)
                trace.append({"step": "工具返回", "detail": json.dumps(result, ensure_ascii=False)[:120]})
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False),
                })

        if blocked_write or session["status"] != "human":
            return "暂时无法确认结果，请补充一下您要查询的内容。", "LLM"
        return "这个问题我需要人工同事确认一下，已经帮您转过去了。", "LLM"
