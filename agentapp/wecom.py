"""Read-only WeChat Customer Service preview. No reply API or business service."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import sqlite3
from typing import Callable
from urllib.parse import urlencode

from .action_policy import EXPLICIT_UPDATE, action_for
from .knowledge import KnowledgeBase
from .paths import DEFAULT_CONFIG_PATH, DEFAULT_SKILLS_DIR
from .skills import SkillRegistry
from .triage import TriageRouter


class PreviewError(Exception):
    """Only fixed messages and numeric API error codes may be displayed."""


def _digest(*fields: str) -> str:
    return sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def _valid(value, limit=256):
    return isinstance(value, str) and bool(value.strip()) and len(value.encode("utf8")) <= limit


@dataclass(frozen=True, repr=False)
class Scope:
    tenant: str
    corp: str
    account: str
    tester: str

    def __post_init__(self):
        if not all(_valid(v) and v == v.strip() for v in vars(self).values()):
            raise PreviewError("必须指定租户、企业、专用客服账号和一名测试用户。")

    @property
    def key(self):
        # Changing the approved tester must not silently skip that tester's history.
        return _digest(self.tenant, self.corp, self.account, self.tester)


class WeComFeed:
    """Use an existing short-lived app access_token. Never follow redirects."""
    def __init__(self, access_token: str):
        if not _valid(access_token, 2048):
            raise PreviewError("请在本机进程中配置临时访问凭证。")
        self._token = access_token

    def __call__(self, account: str, cursor: str) -> dict:
        # Manual sync deliberately omits the optional callback token. No polling.
        params = {"open_kfid": account, "limit": 100}
        if cursor:
            params["cursor"] = cursor
        path = "/cgi-bin/kf/sync_msg?" + urlencode({"access_token": self._token})
        conn = HTTPSConnection("qyapi.weixin.qq.com", timeout=8)
        try:
            conn.request("POST", path, body=json.dumps(params).encode(),
                         headers={"Content-Type": "application/json"})
            reply = conn.getresponse()
            if reply.status != 200:
                raise PreviewError("微信客服读取失败，请检查网络和权限。")
            raw = reply.read(2_000_001)
            if len(raw) > 2_000_000:
                raise PreviewError("微信客服返回内容过大。")
            return json.loads(raw)
        except (OSError, HTTPException, ValueError, RecursionError):
            # Do not forward server messages, URLs, tokens, or the response body.
            raise PreviewError("微信客服接口不可用或返回格式错误。") from None
        finally:
            conn.close()


class Advisor:
    """Only dispatch to local triage and, for the synthetic demo, its KB."""
    def __init__(self, demo_kb: KnowledgeBase | None = None):
        config = json.loads(DEFAULT_CONFIG_PATH.read_bytes())
        self.router = TriageRouter(SkillRegistry.load(DEFAULT_SKILLS_DIR),
                                   config["safety"]["handoff_keywords"])
        self.demo_kb = demo_kb

    def suggest(self, text: str, tenant: str) -> dict:
        action = action_for(text)
        if action.hold:
            return {"suggestion": "暂缓操作，确认意图"}
        if action.cancel or EXPLICIT_UPDATE.search("".join(text.split())):
            return {"suggestion": "核实工单归属与操作授权"}
        decision = self.router.route(text)
        if decision.skill == "order-query":
            return {"suggestion": "先核验客户身份与订单归属"}
        if decision.skill == "human-handoff":
            return {"suggestion": "建议由人工接待"}
        if decision.skill == "after-sales":
            return {"suggestion": "追问故障现象" if decision.need_clarify else "人工核实报修需求"}
        if decision.skill == "product-consult":
            item = {"suggestion": "核对产品资料"}
            if self.demo_kb is not None:
                hits = self.demo_kb.search(text, tenant_id=tenant)
                if hits:
                    item["demo_evidence"] = hits[0][0]["title"]
            return item
        return {"suggestion": "说明助手身份" if self.router.is_identity_question(text) else "人工确认需求"}


def _page(response, visited):
    if not isinstance(response, dict) or type(response.get("errcode")) is not int:
        raise PreviewError("缺少有效的接口状态。")
    if response["errcode"]:
        raise PreviewError(f"微信客服读取失败，错误码 {response['errcode']}。")
    messages, cursor, more = (response.get(k) for k in ("msg_list", "next_cursor", "has_more"))
    if (not isinstance(messages, list) or len(messages) > 1000 or not _valid(cursor, 64)
            or type(more) is not int or more not in (0, 1)):
        raise PreviewError("无效的微信客服分页数据。")
    if cursor in visited and (messages or more):
        raise PreviewError("分页位置没有前进，已停止读取。")
    return messages, cursor, bool(more)


def _inbound(row: dict, scope: Scope):
    if not isinstance(row, dict):
        raise PreviewError("无效的消息记录。")
    if row.get("origin") != 3 or row.get("msgtype") != "text":
        return None
    if not _valid(row.get("open_kfid")) or not _valid(row.get("external_userid")):
        raise PreviewError("客户消息缺少来源标识。")
    if row["open_kfid"] != scope.account or row["external_userid"] != scope.tester:
        return None
    text = row.get("text")
    content = text.get("content") if isinstance(text, dict) else None
    if (not _valid(row.get("msgid")) or not _valid(content, 16384)
            or type(row.get("send_time")) is not int or row["send_time"] <= 0):
        raise PreviewError("测试消息格式不完整。")
    return row["msgid"], content.strip()


def preview(db: sqlite3.Connection, scope: Scope, fetch: Callable[[str, str], dict],
            advisor: Advisor, *, max_pages: int = 1) -> dict:
    """A bounded batch saves its cursor and message digests together, or neither."""
    if not 1 <= max_pages <= 5:
        raise PreviewError("单次预览只支持 1 至 5 页。")
    db.execute("CREATE TABLE IF NOT EXISTS checkpoints (scope TEXT PRIMARY KEY, cursor TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS seen (digest TEXT PRIMARY KEY)")
    suggestions = []
    ignored = duplicates = 0
    with db:
        # This DB belongs to the manual preview only. Serialize concurrent previews.
        db.execute("BEGIN IMMEDIATE")
        saved = db.execute("SELECT cursor FROM checkpoints WHERE scope=?", (scope.key,)).fetchone()
        cursor = saved[0] if saved else ""
        visited = {cursor}
        for page in range(1, max_pages + 1):
            messages, next_cursor, more = _page(fetch(scope.account, cursor), visited)
            if next_cursor in visited and next_cursor != cursor:
                raise PreviewError("分页位置回退，已停止读取。")
            for row in messages:
                item = _inbound(row, scope)
                if item is None:
                    ignored += 1
                    continue
                msgid, text = item
                inserted = db.execute("INSERT OR IGNORE INTO seen VALUES (?)",
                                      (_digest(scope.key, msgid),)).rowcount
                if not inserted:
                    duplicates += 1
                    continue
                suggestions.append(advisor.suggest(text, scope.tenant))
            visited.add(next_cursor)
            cursor = next_cursor
            if not more:  # has_more can be 1 even for an empty page.
                break
        db.execute("INSERT OR REPLACE INTO checkpoints VALUES (?,?)", (scope.key, cursor))
    return {"pages": page, "has_more": more, "ignored": ignored, "duplicates": duplicates,
            "suggestions": suggestions}
