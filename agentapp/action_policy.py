"""Classify requests before routing. A mention of an action never grants permission by itself."""
from __future__ import annotations

import re
from dataclasses import dataclass

_REF = r"(?:刚刚|刚才|刚|那个|这个|这张|已|已经|最近|最后一张){0,2}(?:提交|创建|登记|新建|开|建|提|报)?过?的?"
_TICKET = r"(?:工单|报修|报障)"
_VERB = r"(?:取消|撤销|撤回|撤掉|删掉)"
_ID = r"(?:[Tt]\d{11,})?"
_POLITE = r"(?:请|麻烦|帮我|给我|把|先|现在|确认|我要|我想|直接|就|将|请你|帮忙|再){0,6}"
# Anchor the entire clause. Free-form tails like “之后多久生效” cannot authorize a write.
_COMMAND = re.compile(
    _POLITE + r"(?:" + _VERB + _REF + _TICKET + _ID
    + r"|" + _REF + _TICKET + _ID + _POLITE + r"(?:" + _VERB + r"|撤了|不要了|不用了))"
    + r"(?:一下|来|吧|了|掉|谢谢){0,3}"
)
_TENTATIVE = re.compile(r"可能|考虑|犹豫|不确定|没决定|先问|先了解|想了解|想知道|打听|是否|暂时不|先别操作|先不要|等一下|等等|先不|算了先|等我确认")
_CONDITIONAL = re.compile(r"假如|如果|假设|万一|比如|倘若|要是|举个例子")
_HOLD = re.compile(r"(?:先|暂时)?(?:别|不要|不用|无需|不必|先不)(?:再|帮我|给我)?(?:处理|操作|跟进|提交|登记|建单|报修|开单)")
_TRANSFER = re.compile(r"(?:转接?|找|接通|叫|联系)(?:个|一下)?(?:人工|真人|工作人员|专员)")
_QUESTION = re.compile(r"[?？]|[吗么呢]$|多久|几天|几分钟|几点|何时|怎么|如何|什么|能否|可否|能不能|是不是|有没有|是否|会不会|可以.{0,10}吗|收费|费用|影响|后果|流程|规则|政策|条件")
TICKET_ID = re.compile(r"(?<![A-Za-z])T\d+", re.I)
ORDER_ID = re.compile(r"[A-Z]{2}\d{9,}", re.I)


@dataclass(frozen=True)
class Action:
    cancel: bool = False
    hold: str = ""


def action_for(text: str) -> Action:
    clean = re.sub(r"\s+", "", text)
    ticket = re.search(_TICKET, clean)
    revoke = ticket and (re.search(_VERB, clean) or re.search(_TICKET + r"(?:先)?(?:撤了|不要了|不用了)", clean))
    if revoke:
        clauses = re.split(r"[，。,；;！!]", clean)
        matches = [c for c in clauses if _COMMAND.fullmatch(c)]
        if (len(matches) == 1 and not _CONDITIONAL.search(clean)
                and not _TENTATIVE.search(clean) and not _QUESTION.search(clean)
                and not re.search(r"别|不要(?!了)|不用再|不撤|不取消|不必|不是|不想|未确认|打住|稍等|等会|[“”「」‘’]", clean)):
            return Action(cancel=True)
        return Action(hold="本次未更改工单。待受理的工单可申请撤销，撤销后将停止跟进。"
                           "如确定要撤销，请回复“确认撤销工单”并附工单号。")
    if _TRANSFER.search(clean) and not re.search(r"不用转|别转|不要转|不需要转", clean):
        if (_TENTATIVE.search(clean) or _CONDITIONAL.search(clean)
                or re.search(r"多久|几分钟|费用|收费|流程|怎么|自动|影响|条件|会不会", clean)):
            return Action(hold="本次未转人工。如果需要接通同事，请明确说“现在帮我转人工”。")
    if (_HOLD.search(clean) and not re.search(r"价格|收费|查询|查一下|先查|告诉我", clean)):
        return Action(hold="我先不操作，本次未更改工单。")
    if ((_CONDITIONAL.search(clean) or _TENTATIVE.search(clean) or re.search(r"如何|怎么申请|怎么提交", clean))
            and (ticket or re.search(r"白屏|报错|故障|异常|闪退|失败|卡死|打不开|超时", clean))
            and not re.search(r"已经|每次|刚才发生|刚才出现", clean)):
        return Action(hold="本次未创建工单。实际遇到故障时，请说明页面和操作步骤，并确认是否需要报修。")
    return Action()
