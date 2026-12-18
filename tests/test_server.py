from __future__ import annotations

import http.cookiejar
import json
import shutil
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import server as server_module

ROOT = Path(__file__).resolve().parents[1]


def _prepare_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for name in ("customers.json", "orders.json", "knowledge.json"):
        shutil.copy(ROOT / "data" / name, data_dir / name)

    customers_path = data_dir / "customers.json"
    customers = json.loads(customers_path.read_text(encoding="utf-8"))
    customers.append({
        "id": "c9",
        "tenant_id": "t2",
        "name": "王二",
        "company": "第二租户公司",
        "title": "负责人",
        "avatar": "王",
        "color": "#123456",
        "tag": "t2",
    })
    customers_path.write_text(json.dumps(customers, ensure_ascii=False, indent=2), encoding="utf-8")

    orders_path = data_dir / "orders.json"
    orders = json.loads(orders_path.read_text(encoding="utf-8"))
    orders.append({
        "order_no": "ZW20261130009",
        "tenant_id": "t2",
        "customer_id": "c9",
        "product": "第二租户产品",
        "amount": 1000,
        "status": "处理中",
        "progress": 5,
        "eta": "预计 2026-12-20 交付",
        "owner": "实施工程师 测试",
        "created": "2026-11-30",
    })
    orders_path.write_text(json.dumps(orders, ensure_ascii=False, indent=2), encoding="utf-8")
    return data_dir


@pytest.fixture
def live_server(tmp_path):
    data_dir = _prepare_data_dir(tmp_path)
    services = server_module.reset_services(data_dir)
    services.auth.create_tenant("t2", "第二租户")
    services.auth.create_user("t2", "admin2", "password123", "admin")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_module.Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)
    server_module.reset_services(tmp_path / "unused")


class Client:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def request(self, method: str, path: str, data=None, headers=None, csrf: bool = True):
        headers = dict(headers or {})
        payload = None
        if data is not None:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        if csrf and method == "POST" and self.csrf:
            headers.setdefault("X-CSRF-Token", self.csrf)
        req = urllib.request.Request(
            self.base_url + path, data=payload, headers=headers, method=method
        )
        try:
            with self.opener.open(req, timeout=10) as response:
                body = response.read().decode("utf-8")
                return response.status, json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8")
            return exc.code, json.loads(body) if body else {}

    def login(self, tenant="t1", username="admin", password="admin123", expected=200):
        status, body = self.request(
            "POST", "/api/login",
            {"tenant": tenant, "username": username, "password": password},
            csrf=False,
        )
        assert status == expected, body
        if status == 200:
            self.csrf = body["csrf_token"]
        return status, body


def test_login_required_and_cookie_session(live_server):
    client = Client(live_server)
    status, body = client.request("GET", "/api/state?customer_id=c1")
    assert status == 401
    assert body["error"] == "unauthorized"

    status, body = client.login(password="wrong-password", expected=401)
    assert "invalid" in body["error"]

    client.login()
    assert any(cookie.name == "aics_session" for cookie in client.jar)

    status, body = client.request("GET", "/api/me")
    assert status == 200
    assert body["user"]["tenant_id"] == "t1"
    assert body["user"]["role"] == "admin"
    assert body["csrf_token"] == client.csrf

    status, body = client.request("GET", "/api/state?customer_id=c1")
    assert status == 200
    assert body["customer"]["id"] == "c1"
    assert body["runtime"]["tenant_id"] == "t1"

    status, body = client.request("GET", "/api/skills")
    assert status == 200
    assert len(body["skills"]) == 4


def test_post_requires_csrf_and_logout_revokes_session(live_server):
    client = Client(live_server)
    client.login()

    status, body = client.request("POST", "/api/chat", {"customer_id": "c1", "text": "你好"}, csrf=False)
    assert status == 403
    assert "csrf" in body["error"]

    status, body = client.request("POST", "/api/chat", {"customer_id": "c1", "text": "你好"})
    assert status == 200
    assert any(m["role"] == "agent" for m in body["session"]["messages"])

    status, body = client.request("POST", "/api/logout", {}, csrf=False)
    assert status == 403
    status, body = client.request("POST", "/api/logout", {})
    assert status == 200
    status, body = client.request("GET", "/api/me")
    assert status == 401


def test_tenant_data_isolation(live_server):
    t1 = Client(live_server)
    t1.login()

    status, _ = t1.request("GET", "/api/state?customer_id=c9")
    assert status == 400  # t2's customer is invisible to t1
    status, _ = t1.request("POST", "/api/chat", {"customer_id": "c9", "text": "查订单"})
    assert status == 400

    t2 = Client(live_server)
    t2.login(tenant="t2", username="admin2", password="password123")

    status, body = t2.request("GET", "/api/state?customer_id=c9")
    assert status == 200
    assert [o["order_no"] for o in body["orders"]] == ["ZW20261130009"]
    assert all(c["id"] == "c9" for c in body["customers"])

    status, _ = t2.request("GET", "/api/state?customer_id=c1")
    assert status == 400
    status, _ = t2.request("POST", "/api/chat", {"customer_id": "c1", "text": "你们怎么收费"})
    assert status == 400

    status, body = t2.request("POST", "/api/chat", {"customer_id": "c9", "text": "我的订单进度怎么样"})
    assert status == 200
    assert any(m["role"] == "agent" for m in body["session"]["messages"])


def test_roles_and_admin_user_management(live_server):
    agent = Client(live_server)
    agent.login(username="agent", password="agent123")
    status, _ = agent.request("GET", "/api/admin/users")
    assert status == 403
    status, _ = agent.request(
        "POST", "/api/admin/users",
        {"username": "newagent", "password": "password123", "role": "agent"},
    )
    assert status == 403

    admin = Client(live_server)
    admin.login()
    status, body = admin.request("GET", "/api/admin/users")
    assert status == 200
    assert {u["username"] for u in body["users"]} == {"admin", "agent"}
    assert all("password_hash" not in u for u in body["users"])

    status, body = admin.request(
        "POST", "/api/admin/users",
        {"username": "newagent", "password": "password123", "role": "agent", "tenant_id": "t2"},
    )
    assert status == 201
    # Tenant comes from the authenticated admin, never from the request body.
    assert body["user"]["tenant_id"] == "t1"

    status, _ = admin.request(
        "POST", "/api/admin/users",
        {"username": "newagent", "password": "password456", "role": "agent"},
    )
    assert status == 409
    status, _ = admin.request(
        "POST", "/api/admin/users",
        {"username": "badrole", "password": "password123", "role": "owner"},
    )
    assert status == 400
    status, _ = admin.request(
        "POST", "/api/admin/users",
        {"username": "shortpw", "password": "short", "role": "agent"},
    )
    assert status == 400

    new_agent = Client(live_server)
    new_agent.login(username="newagent", password="password123")
    status, _ = new_agent.request("GET", "/api/state?customer_id=c1")
    assert status == 200


def test_admin_cannot_list_other_tenants_users(live_server):
    t2 = Client(live_server)
    t2.login(tenant="t2", username="admin2", password="password123")
    status, body = t2.request("GET", "/api/admin/users")
    assert status == 200
    assert body["tenant_id"] == "t2"
    assert {u["username"] for u in body["users"]} == {"admin2"}


def test_chat_triage_with_isolated_state(live_server, monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    client = Client(live_server)
    client.login()

    def chat(text):
        status, data = client.request("POST", "/api/chat", {"customer_id": "c1", "text": text})
        assert status == 200
        assert data["runtime"]["router"] == "triage"
        return data["session"]

    session = chat("不需要转人工，先告诉我怎么收费")
    assert session["status"] == "ai"
    assert "价格" in session["messages"][-1]["intent"]
    session = chat("想报修，麻烦登记个工单")
    assert "报错提示" in session["messages"][-1]["text"]
    assert not server_module.get_services().agent_for("t1").tickets
    assert chat("现在请帮我接人工")["status"] == "human"
