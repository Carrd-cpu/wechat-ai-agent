"""微信客服只读预览。默认仅使用内置的合成消息。"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agentapp.knowledge import KnowledgeBase
from agentapp.paths import DEFAULT_DATA_DIR
from agentapp.wecom import Advisor, PreviewError, Scope, WeComFeed, preview


def demo():
    scope = Scope("t1", "synthetic-corp", "synthetic-account", "synthetic-tester")

    def message(i, content, **changes):
        row = dict(msgid=f"demo-{i}", open_kfid=scope.account, external_userid=scope.tester,
                   origin=3, msgtype="text", send_time=1700000000 + i, text={"content": content})
        return {**row, **changes}

    rows = [
        message(1, "POC 试用要收费吗？"),
        message(2, "帮我看看订单 ZW20261115001 的进度。"),
        message(3, "打开工作台就白屏，请报修。"),
        message(4, "我只问一下，能转人工吗？先别转。"),
        message(5, "麻烦帮我转人工"),
        message(6, "确认撤销工单"),
        message(7, "客服人员回复", origin=5),
        message(8, "其他账号", open_kfid="another-account"),
        message(9, "未授权客户", external_userid="another-user"),
        {"origin": 4, "msgtype": "event"},
        {"origin": 3, "msgtype": "image"},
    ]
    pages = {
        "": dict(errcode=0, msg_list=rows[:3], has_more=1, next_cursor="page-two"),
        "page-two": dict(errcode=0, msg_list=[], has_more=1, next_cursor="page-three"),
        "page-three": dict(errcode=0, msg_list=rows[2:], has_more=0, next_cursor="done"),
    }
    kb = KnowledgeBase.load(DEFAULT_DATA_DIR / "knowledge.json", mode="hybrid")
    with closing(sqlite3.connect(":memory:")) as db:
        return preview(db, scope, lambda account, cursor: pages[cursor], Advisor(kb), max_pages=3)


def live():
    scope = Scope(*(os.environ.get(key, "") for key in (
        "WECOM_TENANT_ID", "WECOM_CORP_ID", "WECOM_OPEN_KFID", "WECOM_TEST_EXTERNAL_USERID"
    )))
    feed = WeComFeed(os.environ.get("WECOM_ACCESS_TOKEN", ""))
    state_dir = Path.home() / ".wechat-ai-agent"
    state_dir.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(state_dir / "wecom-preview.db")) as db:
        return preview(db, scope, feed, Advisor())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--live", action="store_true", help="仅从已获授权的测试客服账号读取一页，需预先配置环境变量")
    args = parser.parse_args(argv)
    try:
        report = live() if args.live else demo()
    except PreviewError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        print("预览失败，请检查本地配置及预览数据库。", file=sys.stderr)
        return 1
    print("微信客服只读预览 · " + ("授权测试账号" if args.live else "离线合成消息"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("仅供人工复核，未发送回复、操作工单或转接。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
