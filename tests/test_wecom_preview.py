"""All WeCom tests use synthesized pages and a mock HTTPS connection."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from unittest.mock import Mock, patch

import pytest

from agentapp.wecom import Advisor, PreviewError, Scope, WeComFeed, preview
from scripts import wecom_preview as cli


SCOPE = Scope("tenant-private", "company-private", "account-private", "visitor-private")


def inbound(**extra):
    return {**dict(origin=3, msgtype="text", open_kfid=SCOPE.account, external_userid=SCOPE.tester,
                   msgid="id-private", send_time=1600000000, text={"content": "登录白屏 text-private"}), **extra}


def batch(rows=None, cursor="checkpoint", more=0):
    return dict(errcode=0, msg_list=rows or [], next_cursor=cursor, has_more=more)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        yield conn


@pytest.fixture(autouse=True)
def no_network_or_business_service(monkeypatch):
    for entry in ("socket.socket.connect", "agentapp.service.CustomerServiceAgent.__init__",
                  "agentapp.service.chat_completion", "agentapp.tools.ToolBox.__init__"):
        monkeypatch.setattr(entry, Mock(side_effect=AssertionError(entry)))


def test_demo_filters_staff_events_media_other_accounts_and_replays(monkeypatch):
    monkeypatch.setenv("WECOM_ACCESS_TOKEN", "must-not-use")
    monkeypatch.setattr(cli, "live", Mock(side_effect=AssertionError("must be offline")))
    with patch("agentapp.wecom.HTTPSConnection", side_effect=AssertionError("no network")):
        assert cli.main([]) == 0
        result = cli.demo()
    assert (result["pages"], result["ignored"], result["duplicates"]) == (3, 5, 1)
    assert len(result["suggestions"]) == 6
    assert result["suggestions"][0]["demo_evidence"] == "试用与 POC"
    assert "核验" in result["suggestions"][1]["suggestion"]
    assert "暂缓" in result["suggestions"][3]["suggestion"]
    assert "核实工单" in result["suggestions"][5]["suggestion"]


def test_restart_only_keeps_digests_and_cursor(tmp_path):
    path = tmp_path / "private-test.db"
    read = Mock(side_effect=[batch([inbound(), inbound()], more=1),
                             batch([inbound()], "next")])
    for i in range(2):
        with closing(sqlite3.connect(path)) as db:
            result = preview(db, SCOPE, read, Advisor())
            assert result["duplicates"] == 1 and len(result["suggestions"]) == 1 - i
            assert result["has_more"] == (i == 0)
            assert db.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 1
        assert "private" not in json.dumps(result)
        assert b"private" not in path.read_bytes()
    assert [c.args for c in read.call_args_list] == [(SCOPE.account, ""), (SCOPE.account, "checkpoint")]


@pytest.mark.parametrize("field", ["tenant", "corp", "account", "tester"])
def test_scope_isolates_position_and_dedup(db, field):
    other = Scope(**{**vars(SCOPE), field: "other"})
    for scope in (SCOPE, other):
        read = Mock(return_value=batch([inbound(open_kfid=scope.account, external_userid=scope.tester)]))
        assert len(preview(db, scope, read, Advisor())["suggestions"]) == 1
        read.assert_called_once_with(scope.account, "")


@pytest.mark.parametrize("bad", [
    {"errcode": 40014, "errmsg": "private"},
    {"errcode": False}, {"errcode": 0, "has_more": 0},
    batch([inbound(msgid="")]), batch([inbound(text=None)]), batch([inbound(send_time=True)]),
    batch([inbound(external_userid=None)]), batch([inbound(open_kfid="")]),
    batch(cursor="太长" * 12), batch(cursor=""), batch(more=2),
    batch(cursor="second", more=1), batch(cursor="first", more=0),
])
def test_failed_batch_preserves_last_good_position_and_retries(db, bad):
    advisor = Advisor()
    preview(db, SCOPE, Mock(return_value=batch(cursor="first")), advisor)
    read = Mock(side_effect=[batch([inbound()], "second", 1), bad])
    with pytest.raises(PreviewError) as exc:
        preview(db, SCOPE, read, advisor, max_pages=2)
    assert "private" not in str(exc.value)
    assert not db.in_transaction
    assert not db.execute("SELECT * FROM seen").fetchall()
    retry = Mock(return_value=batch([inbound()], "retried"))
    assert len(preview(db, SCOPE, retry, advisor)["suggestions"]) == 1
    retry.assert_called_once_with(SCOPE.account, "first")


def test_advice_failure_rolls_back_dedup(db):
    advisor = Mock()
    advisor.suggest.side_effect = RuntimeError("synthetic failure")
    page = Mock(return_value=batch([inbound()]))
    with pytest.raises(RuntimeError):
        preview(db, SCOPE, page, advisor)
    assert len(preview(db, SCOPE, page, Advisor())["suggestions"]) == 1
    assert all(c.args[1] == "" for c in page.call_args_list)


def test_live_requires_config_before_opening_anything(monkeypatch, capsys):
    monkeypatch.delenv("WECOM_TEST_EXTERNAL_USERID", raising=False)
    monkeypatch.setenv("WECOM_ACCESS_TOKEN", "private")
    with patch("agentapp.wecom.HTTPSConnection", side_effect=AssertionError("network")), \
            patch("sqlite3.connect", side_effect=AssertionError("database")):
        assert cli.main(["--live"]) == 1
    assert "private" not in capsys.readouterr().err


def test_live_uses_only_sync_and_no_demo_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for key, value in zip(("TENANT_ID", "CORP_ID", "OPEN_KFID", "TEST_EXTERNAL_USERID"),
                          vars(SCOPE).values(), strict=True):
        monkeypatch.setenv("WECOM_" + key, value)
    monkeypatch.setenv("WECOM_ACCESS_TOKEN", "private&x=1")
    reply = batch([inbound(text={"content": "POC 试用要收费吗？"})], "next")
    with patch("agentapp.wecom.HTTPSConnection") as connection, \
            patch("agentapp.wecom.KnowledgeBase.load", side_effect=AssertionError("no demo KB")):
        conn = connection.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(reply).encode()
        assert cli.main(["--live"]) == 0
        connection.assert_called_once_with("qyapi.weixin.qq.com", timeout=8)
        conn.request.assert_called_once()
        call = conn.request.call_args
        assert call.args == ("POST", "/cgi-bin/kf/sync_msg?access_token=private%26x%3D1")
        assert json.loads(call.kwargs["body"]) == {"open_kfid": SCOPE.account, "limit": 100}
        conn.close.assert_called_once()
    captured = capsys.readouterr()
    assert "核对产品资料" in captured.out
    assert "private" not in captured.out + captured.err and "POC" not in captured.out
    assert b"private" not in (tmp_path / ".wechat-ai-agent/wecom-preview.db").read_bytes()


@pytest.mark.parametrize("status", [302, 500, 200, None])
def test_never_follows_redirects_or_exposes_raw_errors(status):
    with patch("agentapp.wecom.HTTPSConnection") as connection:
        conn = connection.return_value
        if status:
            conn.getresponse.return_value.status = status
            conn.getresponse.return_value.read.return_value = b"private"
        else:
            conn.request.side_effect = OSError("private")
        with pytest.raises(PreviewError) as exc:
            WeComFeed("private")(SCOPE.account, "cursor")
        assert "private" not in str(exc.value)
        conn.request.assert_called_once()
        assert json.loads(conn.request.call_args.kwargs["body"])["cursor"] == "cursor"
        conn.close.assert_called_once()
