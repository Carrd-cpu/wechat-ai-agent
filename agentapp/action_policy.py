"""Classify requests before routing. A mention of an action never grants permission by itself."""
from __future__ import annotations

import re
from dataclasses import dataclass

_REF = r"(?:刚刚|刚才|刚|那个|这个|这张|那张|这次|已|已经|最近|最后一张){0,2}(?:提交|创建|登记|新建|开|建|提|报)?过?的?"
_TICKET = r"(?:(?:报修|报障)?工单|报修|报障)"
_ORDER_REF = r"(?:(?:订单)?[A-Za-z]{2}\d{9,}的?)?"
_VERB = r"(?:取消|撤销|撤回|撤掉|删掉)"
_ID = r"(?:[Tt]\d{11,})?"
_POLITE = r"(?:请|麻烦|帮我|给我|把|先|现在|确认|确定|我要|我想|直接|就|将|请你|帮忙|再){0,6}"
# Anchor the entire clause. Free-form tails like “之后多久生效” cannot authorize a write.
_COMMAND = re.compile(
    _POLITE + r"(?:" + _VERB + _ORDER_REF + _REF + _TICKET + _ID
    + r"|" + _REF + _TICKET + _ID + _POLITE + r"(?:" + _VERB + r"|撤了|不要了|不用了))"
    + r"(?:一下|来|吧|了|掉|谢谢){0,3}"
)
_TENTATIVE = re.compile(r"可能|考虑|犹豫|不确定|没决定|先问|先了解|想了解|想知道|打听|是否|暂时不|先别操作|先不要|等一下|等等|先不|算了先|等我确认")
_CONDITIONAL = re.compile(r"假如|如果|假设|万一|比如|倘若|要是|举个例子")
_HOLD = re.compile(r"(?:先|暂时)?(?:别|不要|不用|无需|不必|先不)(?:再|帮我|给我)?(?:处理|操作|跟进|提交|登记|建单|报修|开单)")
_TRANSFER = re.compile(r"(?:转接?|找|接通?|叫|联系)(?:个|一下)?(?:人工(?!智能)|真人|工作人员|专员)")
DECLINE_TRANSFER = re.compile(
    r"(?:别|不要|不用|不需要|不想|暂不|先不|不必|无需)(?:再|帮我|给我){0,2}"
    r"(?:转接?(?!账|发|换|写)|接(?:通)?(?:人工|真人)|找(?:人工|真人))"
)
_QUOTATION = re.compile(r"“[^”]*”|「[^」]*」|‘[^’]*’|\"[^\"]*\"|'[^']*'")
_OTHER_REQUEST = re.compile(r"查下|查一下|请查|报价|价格|发票|营业时间|服务时间|订单|怎么收费|基础版|标准版")
_DRAFT_STOP = re.compile(r"(?:等等[，,])?(?:请|先)?取消(?:这次|本次)报修[，,](?:先)?(?:别|不要|不用)(?:提交|登记|建单)[。！!]?")
RESPONSE_TIME = re.compile(r"(?:售后|线上故障|工单).{0,12}(?:多久|多少|几分钟|几小时).{0,8}响应")
_TAKEBACK = re.compile(r"算了|不用了|不要了|改主意|继续处理|保留|等一等|先留着|先缓缓|没想好")
_DECLINE_UPDATE = re.compile(r"(?:不要|别|不用|不必|无需|先不|不想).{0,10}(?:写进|记录|写入|记到|补充|补一句|追加|更新)")
_QUOTED = re.compile(r"""["'“”「」‘’]""")
_BAD_TICKET_ID = re.compile(r"(?<![A-Za-z])[Tt](?!\d{11,}(?![A-Za-z0-9_-]))(?:\d|[-_]|[A-Za-z]+\d)")
_BAD_ORDER_ID = re.compile(r"(?<![A-Za-z])ZW(?!\d{9,}(?![A-Za-z0-9_-]))(?:\d|[-_])", re.I)
# Only an explicit update with a distinct payload may omit the original fault.
EXPLICIT_UPDATE = re.compile(
    r"(?:工单(?:[Tt]\d+)?(?:里|上)?(?:补一句|(?:补充|追加)(?:一条|说明|一下|信息|情况)?)"
    r"|(?:补充|追加)到(?:刚才的|这张|当前的)?工单(?:里|上)?)(?:吧|下)?"
)
_QUESTION = re.compile(r"[?？]|[吗么呢]$|多久|几天|几分钟|几点|何时|怎么|如何|什么|能否|可否|能不能|是不是|有没有|是否|会不会|可以.{0,10}吗|收费|费用|影响|后果|流程|规则|政策|条件")
TICKET_ID = re.compile(r"(?<![A-Za-z])T\d+", re.I)
ORDER_ID = re.compile(r"[A-Z]{2}\d{9,}", re.I)


@dataclass(frozen=True)
class Action:
    cancel: bool = False
    hold: str = ""
    abandon_draft: bool = False
    append: bool = False


def unquoted(text: str) -> str:
    """Quoted words can be retrieval evidence, but cannot authorize an action."""
    return _QUOTATION.sub("，", text)


def blocks_automatic_handoff(text: str) -> bool:
    """A refusal or quoted transfer cannot be used to justify a KB miss fallback."""
    clean = re.sub(r"\s+", "", text)
    active = unquoted(clean)
    return bool(DECLINE_TRANSFER.search(active) or (_TRANSFER.search(clean) and not _TRANSFER.search(active)))


def _transfer_hold(clean: str) -> bool:
    active = unquoted(clean)
    transfer = _TRANSFER.search(active)
    if not transfer:
        return bool(_TRANSFER.search(clean) and not _OTHER_REQUEST.search(active))
    if DECLINE_TRANSFER.search(active, transfer.end()):
        return not _OTHER_REQUEST.search(active[transfer.end():])
    if _TAKEBACK.search(active, transfer.end()) or re.search(r"我问问|先别接", active[transfer.end():]):
        return True
    # A separate question or an earlier topic being dropped need not veto a
    # later explicit request. Interpret hedges in the transfer's own clause.
    clause = next(part for part in re.split(r"[，。；！？,;!?]", active) if _TRANSFER.search(part))
    if DECLINE_TRANSFER.search(clause):
        return False
    return bool(_TENTATIVE.search(clause) or _CONDITIONAL.search(active) or _QUOTED.search(active)
                or re.search(r"只问|只是问|问问|多久|几分钟|费用|收费|流程|怎么|自动|影响|条件|会不会", clause)
                or re.search(r"(?:能|可以|能不能)(?:帮我|给我)?转接?(?:人工|真人)(?:客服)?[吗么？?]", active))


def action_for(text: str) -> Action:
    clean = re.sub(r"\s+", "", text)
    ticket = re.search(_TICKET, clean)
    # Never silently discard a supplied ID during service-side matching. A
    # malformed reference must not fall back to the last customer's ticket.
    if (ticket or "补充" in clean) and (
            _BAD_TICKET_ID.search(clean) or _BAD_ORDER_ID.search(clean)
            or any(pattern.findall(text) != pattern.findall(clean) for pattern in (ORDER_ID, TICKET_ID))):
        return Action(hold="本次未更改工单，请核对单号格式。")
    if _DRAFT_STOP.fullmatch(clean):
        return Action(abandon_draft=True)
    revoke = ticket and (re.search(_VERB, clean) or re.search(_TICKET + r"(?:先)?(?:别|不要)?(?:撤了|不要了|不用了)", clean))
    if revoke:
        clauses = re.split(r"[，。,；;！!]", clean)
        matches = [c for c in clauses if _COMMAND.fullmatch(c)]
        if (len(matches) == 1 and not re.search(r"追加|补充|补一句|另开|新建", clean)
                and not _CONDITIONAL.search(clean)
                and not _TENTATIVE.search(clean) and not _QUESTION.search(clean)
                and not _QUOTED.search(clean)
                and not re.search(r"别|不要(?!了)|不用再|不撤|不取消|不必|不是|不想|未确认|打住|稍等|等会", clean)
                and not _TAKEBACK.search(clean.split(matches[0], 1)[1])):
            return Action(cancel=True)
        return Action(hold="本次未更改工单。待受理的工单可申请撤销，撤销后将停止跟进。"
                           "如确定要撤销，请回复“确认撤销工单”并附工单号。")
    if _DECLINE_UPDATE.search(clean):
        return Action(hold="本次未更改工单。")
    update = EXPLICIT_UPDATE.search(clean)
    if update:
        payload = ORDER_ID.sub("", TICKET_ID.sub("", clean[update.end():])).strip("，。；！,;!：:")
        if (len(payload) < 4 or not re.match(r"[，。；,;：:]", clean[update.end():])
                or _CONDITIONAL.search(clean) or _TENTATIVE.search(clean) or _TAKEBACK.search(clean)
                or _QUOTED.search(clean) or _HOLD.search(clean)
                or re.search(r"[?？]|[吗么呢]($|[，。,])|不打算|不希望|没说|没让|先缓|怎么|如何|什么|是否|能否|先别|不要|不用|另开|另建|新建", clean)):
            return Action(hold="本次未更改工单。如需补充，请明确要追加的情况和工单号。")
        return Action(append=True)
    if _transfer_hold(clean):
        return Action(hold="本次未转人工。如果需要接通同事，请明确说“现在帮我转人工”。")
    if ticket and re.search(r"追加|补一句", clean):
        return Action(hold="本次未更改工单。请确认要补充的工单及具体内容。")
    if re.search(r"可以补充|能否补充|怎么补充|补充(?:一下|一条|说明).*[？?]", clean):
        return Action(hold="本次未更改工单。请确认要追加的具体信息。")
    if (_HOLD.search(clean) and not re.search(r"价格|收费|查询|查一下|先查|告诉我", clean)):
        return Action(hold="我先不操作，本次未更改工单。")
    if ((_CONDITIONAL.search(clean) or _TENTATIVE.search(clean) or re.search(r"如何|怎么申请|怎么提交", clean))
            and not RESPONSE_TIME.search(clean)
            and (ticket or re.search(r"白屏|报错|故障|异常|闪退|失败|卡死|打不开|超时|掉线|登不上去|文件损坏", clean))
            and not re.search(r"已经|每次|刚才发生|刚才出现", clean)):
        return Action(hold="本次未创建工单。实际遇到故障时，请说明页面和操作步骤，并确认是否需要报修。")
    return Action()
