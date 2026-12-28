"""Apply customer-triage before invoking a rule or local-model fallback."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from .action_policy import DECLINE_TRANSFER, EXPLICIT_UPDATE, RESPONSE_TIME, unquoted
from .paths import BASE_DIR
from .routing import ORDER_NO_RE, RoutingDecision, RuleRouter
from .skills import SkillRegistry


def alternatives(terms: Iterable[str]) -> str:
    """Skill authors supply literal phrases, never executable patterns."""
    options = "|".join(re.escape(t) for t in sorted(set(terms), key=lambda s: (-len(s), s)) if t)
    return "(?:" + (options or "(?!)") + ")"


def normalize(text: str) -> str:
    clean = re.sub(r"[^\S\n]+", "", text.strip())
    return re.sub(r"报一?个([修障])", r"报\1", clean)


def _ticket_wording(text: str) -> str:
    # Match the request or refusal without dropping the order from the original message.
    return re.sub(r"(?:给|为)(?:这单|这笔订单|(?:订单)?" + ORDER_NO_RE.pattern + ")", "", normalize(text))


IDENTITY = re.compile(
    r"(?:你|您|对面|这边|(?:跟|和)我(?:聊天|对话)的).{0,6}(?:是|属).{0,3}"
    r"(?:真人|人工|机器人|AI|智能)(?:客服|助手)?(?:还是|吗|啊|[？?]|$)", re.I
)
TRIAL_DEADLINE = re.compile(r"(?:试用|POC).{0,10}(?:到期|截止|结束|哪天|几号)", re.I)
CAPABILITY = re.compile(r"可否|是否|能|可以|支持|会不会|有没有|有何|有哪些|有什么|如何|怎么|区别|多少|会.{1,12}吗")
QUESTION_RISK = re.compile(r"会不会|是否会|能(?:不能|否)避免|会.{0,14}吗|如果.{0,15}(?:怎么办|如何)")
ACTUAL = re.compile(r"已经|一直|刚刚|刚才|昨天|今天|最近|突然|每次|反复|又出现|总是|经常")
COMPANY = re.compile(r"你们|你家|贵司|贵公司|贵方|咱们|贵厂")
PROJECT = re.compile(r"(?:项目|系统|服务|实施|我们|这单|那单|我买).{0,14}(?:进展|阶段|完成|走到|交付|上线|能交|跟进|排到|百分之)")
DURATION = re.compile(r"(?:部署|上线|交付|实施|接入).{0,12}(?:一般|通常|大概|需要|多久|几天|周期|方式|支持)")
DETAIL = re.compile(r"(?:系统|平台|页面|后台|回复|回答|内容|结果|数据|价格|接口|功能|登录|文件|消息|机器人).{0,10}(?:错误|不对|异常|有问题|故障|坏了|不显示|空白|无法|不保存|不响应|出错|不正常|不一致|不见了|不回应|错了|出问题)")
VAGUE_DETAIL = re.compile(r"(?:异常|有问题|故障|出错|出问题|无法|(?:系统|平台|页面|后台|功能)(?:好像|感觉)?(?:有点|哪里|不太)?不对)$")
WARRANTY_DATE = re.compile(r"(?:质保|维保).{0,5}(?:到期|截止|到哪天|到几号)")
REFUND_TERMS = re.compile(r"(?:解约|终止|退订).{0,18}(?:退吗|退还吗|能退|退多少|退不退|怎么退)")
TICKET_REQUEST = re.compile(
    r"(?:重新|再次|继续|恢复)(?:报修|报障|开工单|建工单|建单|提交工单)"
    r"|(?:请|帮我|我要|我想|麻烦|还是|确认|现在可以)(?:帮我|给我)?(?:报修|报障|(?:开|建|提|创建|提交|登记)(?:一个|个|这张)?工单)"
    r"|^(?:报修(?:一下)?|报障(?:一下)?|(?:开|建|提|创建|提交|登记)(?:一个|个)?工单)[吧。！!]*$"
)
ACTION = re.compile(r"(?:申请|我要|要求|帮我|给我|必须|办理|希望|想要|立刻|马上|现在就|拒绝|不给|怎么才能|想).{0,5}$")
REFERRAL = re.compile(r"(?:找|转|联系|叫|让|接通|接|换|要|请(?!问)|安排|跟|给|见|对接).{0,6}$")
CONTACT_INFO = re.compile(r"(?:人工|真人)(?:客服|服务|坐席)?.{0,3}(?:上班|下班|几点|工作时间|服务时间|在线时间|薪资|成本)")
AUTOMATION = re.compile(r"(?:支持|自动|设置|配置|关闭|开启|功能|如何实现).{0,5}(?:转接?|接入|分配)(?:到|给)?$")
REAL_ORDER = re.compile(r"已买|已购|已付|下了单|买的|这笔|那笔|我们(?:的)?(?:项目|系统)|我这|我的")
TRIGGERED = re.compile(r"(?:出现|发生|提示|显示).{0,6}(?:异常|错误|故障)")
WRONG_ANSWER = re.compile(r"(?:答|回复|回答|说|写|显示|识别|算|标)错?成(?!功)了?[^，。？！,?!]{1,24}")
FOLLOWUP_DETAIL = re.compile(r"(?:具体是|提示|报错码|错误码|返回|弹出|显示).{0,8}(?:[45]\d\d|错误|超时|失败|空白|白屏|黑屏|乱码)")
SUPPLEMENT = re.compile(
    r"补充(?:一?下|一?个|一?点|说明|情况|信息|细节|一条|到)|再补充|补一句|忘(?:了|记)?说|漏说"
    r"|还有个?细节|再加一条|其实(?:是|我们|报错|还|有|页面|点)"
)
NEW_TICKET_HINT = re.compile(
    r"另(?:外)?一?个问题|还有(?:一个|个)?问题|新的问题|换个问题"
    r"|再开(?:一个|个)?工单|单独(?:开|建|提|创建)(?:一个|个)?工单"
)

SPLIT = re.compile(r"[，。；！？,;!?、\n]")

# Ablation switches (eval only). Service code always runs with all four enabled.
# priority     : 明确升级诉求、已发生故障、可靠性询问与能力咨询并存时的取舍顺序
# negation     : 被否定的动作/名词不作为诉求，剩余分句继续判断
# order_context: 显式单号提取与上一轮订单号的沿用
# completeness : 区分具体现象与笼统描述，缺失现象时标记 need_clarify
MECHANISMS = ("priority", "negation", "order_context", "completeness")


class TriageRouter:
    """Route high-evidence requests first. The optional model receives only unresolved turns."""

    def __init__(self, skills: SkillRegistry, handoff_keywords=(), model=None, mechanisms=None):
        policy = skills.policies["customer-triage"]
        business = skills.by_name
        self.model = model
        self.name = "triage_v5" if model is not None else "triage"
        unknown = set(mechanisms or ()) - set(MECHANISMS)
        if unknown:
            raise ValueError(f"Unknown mechanisms: {sorted(unknown)}")
        self.mechanisms = frozenset(MECHANISMS if mechanisms is None else mechanisms)
        self.rules = RuleRouter(skills)
        self.neutral = re.compile(alternatives(policy.terms("neutral")))
        self.no_symptom = re.compile(
            r"(?:并没有|并未|没有|没再|未曾|未|没|并非|不是|不会(?![^，。；,;]*吗))(?:遇到|发现|出现|发生|提示|再)?"
            + alternatives([*business["after-sales"].terms("symptoms"), "异常", "问题", "故障"])
        )
        handoff = business["human-handoff"]
        protected = set(handoff_keywords) - {"人工", "真人", "老板"}
        self.risk = re.compile(alternatives([*protected, *handoff.terms("escalate")]))
        self.contacts = re.compile(alternatives(handoff.terms("contacts")))
        staff = alternatives(handoff.terms("staff"))
        self.request_staff = re.compile(
            r"(?:给我|麻烦|请|帮我|能不能|能否|能|我要)(?:帮我|给我)?(?:接通|叫|找|接|安排|转接?)"
            r"(?:一?[个位名]|一下)?(?:你们的?|值班的?)?" + staff + r"(?:来(?:接|处理|吗|聊|$)|接|(?:跟我|和我)(?:聊|谈|说|联系|沟通)|处理|聊|沟通|吗|吧|$)"
        )
        self.declined_staff = re.compile(alternatives(policy.terms("negations"))
                                         + r"(?:再|给我|帮我|叫|请|找|接|安排|转接?|一个|个|位|一位){1,6}" + staff)
        self.dispute = re.compile(alternatives(handoff.terms("dispute")))
        self.declined_ticket = re.compile(
            alternatives([*policy.terms("negations"), "取消", "撤销"])
            + r"(?:再|重新|再次|帮我|给我|提交|开|建|创建|登记|提|报|一个|个|售后|刚才的|这个|这次){0,5}"
            + r"(?:工单|报修|报障|建单)"
        )
        self.negated = re.compile(
            r"(?<!不)(?<!别)" + alternatives(policy.terms("negations"))
            + r"(?:再|给我|帮我|麻烦|想|要|去|来|找|联系|接|转接?|到|给|换|请|你们的?|贵司的?|任何|安排|申请|办理|进行|提出|说|跟|让我){0,6}"
            + alternatives([*protected, *handoff.terms("contacts"), *handoff.terms("escalate"), *handoff.terms("dispute")])
        )
        product = business["product-consult"]
        self.offerings = re.compile(alternatives(product.terms("offerings")))
        self.commercial = re.compile(alternatives(product.terms("commercial")))
        self.policy = re.compile(alternatives(product.terms("policy")))
        self.symptoms = re.compile(alternatives(business["after-sales"].terms("symptoms")))
        self.ticket = re.compile(alternatives(business["after-sales"].terms("ticket")))
        self.progress = re.compile(alternatives(business["order-query"].terms("progress")))
        self.followup = re.compile(alternatives(business["order-query"].terms("followup")))
        orders = business["order-query"]
        self.purchase_status = re.compile(alternatives(orders.terms("purchase")) + r".{0,14}"
                                          + alternatives(orders.terms("milestones")))
        self.interaction_failure = re.compile(
            r"(?:点|按|提交|上传|下载|保存|登录|发送|打开|导出|加载)[^，。？！,?!]{0,16}"
            + alternatives(business["after-sales"].terms("interaction_failures"))
        )
        self.platform = re.compile(alternatives(product.terms("platforms")), re.I)

    @staticmethod
    def is_identity_question(text: str) -> bool:
        return bool(IDENTITY.search(normalize(text)))

    def declines_handoff(self, text: str) -> bool:
        clean = self.neutral.sub("智能", unquoted(normalize(text)))
        return bool(DECLINE_TRANSFER.search(clean) or self.declined_staff.search(clean)) or any(
            self.contacts.search(m.group()) for m in self.negated.finditer(clean)
        )

    def declines_ticket(self, text: str) -> bool:
        return bool(self.declined_ticket.search(unquoted(_ticket_wording(text))))

    def requests_ticket(self, text: str) -> bool:
        active = self._active(unquoted(_ticket_wording(text)))
        return bool(TICKET_REQUEST.search(active) and not re.search(
            r"[?？]|吗|能否|是否|不确认|没确认|没说|不要|别|先不|暂不|不想|假如|如果", active))

    def _active(self, text: str) -> str:
        # 用逗号保留分句边界，避免把前后的词拼成新诉求。
        # “不用转人工，但我要投诉”仍需处理后半句的投诉。
        text = self.declined_staff.sub("，", self.no_symptom.sub("，", text))
        text = self.declined_ticket.sub("，", self.neutral.sub("智能", text))
        # “不给退款”描述商家拒绝退款，属于争议。
        return self.negated.sub(lambda m: m.group() if m.group().startswith("不给") else "，", text)

    def priority_handoff(self, text: str) -> str:
        """Also used before the service rate limit so explicit requests never wait for inference."""
        return self._escalation(normalize(text))

    def _escalation(self, active: str, negate: bool = True) -> str:
        active = unquoted(active)
        declines = list(DECLINE_TRANSFER.finditer(active)) if negate else []
        if declines:
            # Only a subsequent independent request can override a refusal.
            active = re.sub(r"^(?:人工|真人)(?:客服|坐席)?", "", active[declines[-1].end():])
        if negate:
            active = self._active(active)
        refund_question = REFUND_TERMS.search(active)
        callback = re.search(r"联系我|给我回电|给我打电话|回个电话", active)
        for clause in SPLIT.split(active):
            if re.search(r"(?:不给|拒绝).{0,4}退|退款.{0,6}(?:没到|未到|未退|没退|被拒|争议)", clause):
                return "退款争议"
            hit = self.risk.search(clause)
            if hit:
                return hit.group()
            # “同事”等职位名本身不能触发转接，必须是向客服发出的接通请求。
            if self.request_staff.search(clause) and not re.search(
                r"不|别|无需|没|如果|假如|自动|配置|支持|能否设置|我的|我们|我方", clause.replace("能不能", "能")
            ):
                return "请求工作人员接待"
            contact_info = CONTACT_INFO.search(clause)
            identity = IDENTITY.search(clause)
            for hit in self.contacts.finditer(clause):
                prefix, suffix = clause[max(0, hit.start() - 24):hit.start()], clause[hit.end():hit.end() + 24]
                if hit.group() == "人工坐席" and re.match(r"的?(?:费用|报价|价格|收费|单价|套餐|数量)", suffix):
                    continue
                if AUTOMATION.search(prefix) and not re.search(r"现在|请|给我|我要", prefix):
                    continue
                if contact_info and not re.search(r"(?:转|找|联系)(?:个|一下)?$", prefix):
                    continue
                if identity and not REFERRAL.search(prefix):
                    continue
                if (hit.group() == "负责人" and re.match(r"(?:是|叫|谁|信息|姓名)", suffix)
                        and re.search(r"订单|项目|实施|跟进|交付", prefix)):
                    continue
                if (REFERRAL.search(prefix) or not (prefix or suffix)
                        or callback
                        or re.match(r"(?:在吗|呢|在哪|客服[吗呢]?)$", suffix)
                        or re.match(r"(?:来|接|处理|联系我|电话|的电话|热线|号码|服务$|在吗)", suffix)):
                    return hit.group()
            policy = self.policy.search(clause)
            dispute_signal = re.search(r"纠纷|争议|违约|赔偿|解除|退订|解约|退钱|退款[了吧啊]?$", clause)
            for hit in self.dispute.finditer(clause):
                prefix, suffix = clause[max(0, hit.start() - 24):hit.start()], clause[hit.end():hit.end() + 24]
                if refund_question and not re.search(r"我要|帮我|申请|办理|要求", prefix):
                    continue
                if self.policy.match(suffix) or (
                    policy and not re.search(r"(?:申请|办理|要求|我要|想要|给我|进行)$", prefix)
                ):
                    continue
                if ACTION.search(prefix) or re.match(r"(?:申请|被拒|争议)", suffix):
                    return hit.group()
                if not policy and (not prefix or dispute_signal):
                    return hit.group()
        return ""

    def route(self, text: str, context: dict | None = None) -> RoutingDecision:
        """按优先级返回首个匹配结果。明确的升级诉求优先，已发生的故障优先于功能咨询。

        分诊只选择技能。转接、建单和订单归属校验由服务端执行。
        关闭某项 mechanism 时，对应判断不生效，请求落到后续分支或后备路由。
        """
        clean = normalize(text)
        context = context or {}
        priority = "priority" in self.mechanisms
        negate = "negation" in self.mechanisms
        completeness = "completeness" in self.mechanisms
        order_context = context if "order_context" in self.mechanisms else {}
        active = self._active(unquoted(clean)) if negate else clean
        match = ORDER_NO_RE.search(text) if "order_context" in self.mechanisms else None
        number = match.group().upper() if match else None

        def choose(skill, reason, clarify=False):
            return RoutingDecision(skill, order_no=number if skill == "order-query" else None,
                                   need_clarify=clarify, source="rules",
                                   note=f"客服分诊 · {reason} → {skill or '无业务技能'}")

        ticket = self.ticket.search(active)
        # 版本名中的“标准”和服务标准含义不同。
        policy = self.policy.search(active.replace("标准版", "版本"))
        if priority:
            risk = self._escalation(clean, negate)
            if risk:
                return choose("human-handoff", f"升级诉求「{risk}」")
            if REFUND_TERMS.search(active):
                return choose("product-consult", "询问合同退款条款")
            if RESPONSE_TIME.search(active) and not ACTUAL.search(active):
                return choose("product-consult", "询问售后响应时限")
        # 关闭优先级后不再区分可靠性询问，陈述与假设一律按同一顺序匹配。
        hypothetical = priority and bool(QUESTION_RISK.search(active) and not ACTUAL.search(active))
        repair_state = context.get("repair_state")
        wrong_answer = WRONG_ANSWER.search(active) and (
            repair_state == "pending" or ticket or re.search(r"机器人|客服|助手|系统|后台|把.+成", active)
        ) and not re.search(r"能否|可以|能不能|如何|怎么设置|如果|假如|会不会|(?:没|未|并非|不是).{0,15}成", active)
        continuing = repair_state == "pending" and FOLLOWUP_DETAIL.search(active)
        stalled = any(self.interaction_failure.search(c) and not re.search(
            r"没再|没有|不会|不再|从没|从未|避免|如果|假如|演示|怎么设置|如何|能否|可以|能不能|会不会|支持|设为|设置成", c
        ) for c in SPLIT.split(active))
        fault = bool(wrong_answer or continuing or stalled or self.symptoms.search(active)
                     or DETAIL.search(active) or TRIGGERED.search(active))
        concrete = completeness and bool(
            wrong_answer or continuing or stalled or self.symptoms.search(active)
            or any(not VAGUE_DETAIL.search(hit.group()) for hit in DETAIL.finditer(active))
        )
        if negate and self.declines_ticket(clean) and fault:
            return choose(None, "客户已拒绝建单")
        if priority:
            if (repair_state == "submitted" and (SUPPLEMENT.search(active) or EXPLICIT_UPDATE.search(active))
                    and not NEW_TICKET_HINT.search(active) and not hypothetical
                    and not self.declines_ticket(clean)
                    and (fault or EXPLICIT_UPDATE.search(active)
                         or re.search(r"出错|错误码|报错码|截图|日志|故障时间|复现步骤", active))):
                return choose("after-sales", "补充当前报修的故障信息")
            if re.search(r"(?:查询|查看|导出|下载|监控).{0,8}(?:异常|故障|报错)日志", active) and not ACTUAL.search(active):
                return choose("product-consult", "故障日志功能")
            if fault and not hypothetical:
                if completeness and not concrete:
                    return choose("after-sales", "故障描述过于笼统，先追问", clarify=True)
                return choose("after-sales", "已有故障现象")
            if number and WARRANTY_DATE.search(active):
                return choose("order-query", "查询订单维保日期")
            if ((self.dispute.search(active) or ticket) and policy) or CONTACT_INFO.search(active):
                return choose("product-consult", "服务政策")
            if hypothetical and fault:
                return choose("product-consult", "了解可靠性")
            if ticket and re.search(
                r"(?:支持|怎么设置|能否|可以|能不能).{0,6}(?:自动|批量|配置|对接)|(?:哪些|包括|支持).{0,4}售后服务",
                active,
            ):
                return choose("product-consult", "售后流程能力")
        if ticket and not hypothetical and not policy:
            if completeness:
                return choose("after-sales", "报修缺少具体现象，先追问", clarify=True)
            return choose("after-sales", "报修请求")

        if (IDENTITY.search(active) and not self.commercial.search(active.replace("人工坐席", "人工"))
                and not number and "订单" not in active):
            return choose(None, "身份问答")
        if (not number and self.offerings.search(active)
                and re.search(r"(?:支持|可以|能否|能不能|能自动).{0,8}(?:查询|处理|导入|管理|识别|创建|生成).{0,5}订单", active)):
            return choose("product-consult", "订单管理能力")
        if number or re.search(r"订单|单号|我的单子|我的单\b|这单|那单", active):
            return choose("order-query", "订单标识")
        if (order_context.get("last_order_no") and order_context.get("last_order_trial")
                and TRIAL_DEADLINE.search(active) and not re.search(r"一般|通常|收费|价格|费用", active)):
            return choose("order-query", "追问已核实试用订单的期限")
        if DURATION.search(active) and not REAL_ORDER.search(active) and (
            not order_context.get("last_order_no") or re.search(r"通常|一般|方式|周期", active)
        ):
            return choose("product-consult", "售前实施周期")
        if order_context.get("last_order_no") and self.followup.search(active) and not self.commercial.search(active):
            return choose("order-query", "结合上文识别交付追问")
        if self.progress.search(active) or PROJECT.search(active) or self.purchase_status.search(active):
            return choose("order-query", "在办项目进展")
        company = COMPANY.search(active)
        if company and self.platform.search(active) and re.search(r"有|能|支持|可以|提供", active):
            return choose("product-consult", "客户端版本咨询")
        if self.commercial.search(active) or (
            (self.offerings.search(active) or company) and CAPABILITY.search(active)
        ) or (company and re.search(r"公司|团队|分部|分公司|总部|在哪|介绍", active)):
            return choose("product-consult", "售前、公司或产品能力")
        # 模型接收原文，可能重新选中客户已拒绝的动作。这类输入只对剩余诉求做规则匹配。
        if negate and (self.declined_ticket.search(clean) or self.negated.search(clean)
                       or self.declined_staff.search(clean) or self.no_symptom.search(clean)):
            return self.rule_fallback(text, order_context)
        if self.model is not None:
            decision = self.model.route(text, order_context)
            if decision.error:
                return decision
            if decision.source == "semantic":
                if decision.skill is None:
                    fallback = self.rule_fallback(text, order_context)
                    fallback.note = decision.note + "，语义不足，" + fallback.note
                    return fallback
                decision.note += f" → {decision.skill}"
                return decision
            # A backend cannot confer the same authority as an explicit customer request.
            if decision.source == "rules":
                decision.source = "model"
            # 模型只看到了规则无法判断的输入。缺少明确现象时不允许它独自授权写入。
            if decision.skill == "after-sales" and completeness and not concrete:
                decision.need_clarify = True
            decision.note = f"客服分诊 · 模型复核 → {decision.skill or '无业务技能'}"
            # 只提取本轮明示的单号。上一笔订单可帮助识别追问，但不能算作本轮提取结果。
            decision.order_no = number if decision.skill == "order-query" else None
            return decision
        return self.rule_fallback(text, order_context)

    def rule_fallback(self, text: str, context: dict) -> RoutingDecision:
        # Do not reintroduce a contact match that failed the explicit-request check.
        clean = normalize(text)
        active = self._active(clean) if "negation" in self.mechanisms else clean
        fallback = self.rules.route(active, context)
        if "priority" in self.mechanisms and fallback.skill == "human-handoff":
            return RoutingDecision(None, note="客服分诊 · 未明确要求转人工 → 无业务技能")
        if "completeness" in self.mechanisms and fallback.skill == "after-sales":
            return RoutingDecision("after-sales", need_clarify=True, note="客服分诊 · 待补充故障信息 → after-sales")
        fallback.note = f"客服分诊 · 关键词补充 → {fallback.skill or '无业务技能'}"
        return fallback


def make_triage(kind, skills, handoff_keywords, model_dir=None, adapter_dir=None):
    model = None
    if kind == "triage_semantic":
        from .semantic_router import SemanticRouter

        router = TriageRouter(skills, handoff_keywords, SemanticRouter(skills))
        router.name = kind
        return router
    if kind == "triage_v5":
        from .local_router import LocalModelRouter

        adapter = Path(adapter_dir or "training/outputs/LoRA-adapter-v5")
        if not adapter.is_absolute():
            adapter = BASE_DIR / adapter
        model = LocalModelRouter(model_dir=model_dir, adapter_dir=adapter)
    return TriageRouter(skills, handoff_keywords, model)
