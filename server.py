"""零依赖 Web 服务：静态页面 + 多租户登录 + Agent REST API。

启动：python server.py    （默认 http://127.0.0.1:8000）

鉴权（MVP）：
- 租户 + 用户 + 角色（admin / agent）存 SQLite
- 登录后下发 HttpOnly Cookie 会话；所有状态修改请求需携带 X-CSRF-Token
- 首次启动会为演示租户 t1 创建 admin/agent 演示账号（密码可用环境变量覆盖）
"""
from __future__ import annotations

import hmac
import json
import os
import socket
import sys
import threading
import webbrowser
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agent import CustomerServiceAgent
from agentapp.auth import AuthService, AuthValidationError, DuplicateUserError

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
DATA_DIR = Path(os.environ.get("AICS_DATA_DIR", str(BASE_DIR / "data")))
SESSION_COOKIE = "aics_session"
SESSION_TTL_SECONDS = int(os.environ.get("AICS_SESSION_TTL_SECONDS", str(12 * 3600)))
COOKIE_SECURE = os.environ.get("AICS_COOKIE_SECURE", "0") == "1"
LOCK = threading.RLock()


class AppServices:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.auth = AuthService(
            self.data_dir / "state.db",
            session_ttl_seconds=SESSION_TTL_SECONDS,
            seed_demo=True,
        )
        self.agents: dict[str, CustomerServiceAgent] = {}

    def agent_for(self, tenant_id: str) -> CustomerServiceAgent:
        if tenant_id not in self.agents:
            self.agents[tenant_id] = CustomerServiceAgent(data_dir=self.data_dir, tenant_id=tenant_id)
        return self.agents[tenant_id]


_SERVICES: AppServices | None = None


def get_services() -> AppServices:
    global _SERVICES
    if _SERVICES is None:
        _SERVICES = AppServices(DATA_DIR)
    return _SERVICES


def reset_services(data_dir: Path | str | None = None) -> AppServices:
    """Reinitialize global services (used by tests to isolate state)."""
    global _SERVICES, DATA_DIR
    if data_dir is not None:
        DATA_DIR = Path(data_dir)
    _SERVICES = AppServices(DATA_DIR)
    return _SERVICES


class Handler(SimpleHTTPRequestHandler):
    server_version = "AICustomerService/1.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    # ---------------- 基础 ---------------- #
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):  # 控制台只保留错误，避免刷屏
        if len(args) > 1 and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    def _send_json(self, data, status: int = 200, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    # ---------------- 会话与 CSRF ---------------- #
    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        if not raw:
            return ""
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return ""
        morsel = jar.get(SESSION_COOKIE)
        return morsel.value if morsel else ""

    def _session(self) -> dict | None:
        return get_services().auth.get_session(self._cookie_token())

    def _require_session(self) -> dict | None:
        ctx = self._session()
        if ctx is None:
            self._send_json({"error": "unauthorized"}, 401)
            return None
        return ctx

    def _require_csrf(self, ctx: dict) -> bool:
        supplied = self.headers.get("X-CSRF-Token", "")
        if not supplied or not hmac.compare_digest(supplied, ctx["csrf_token"]):
            self._send_json({"error": "invalid csrf token"}, 403)
            return False
        return True

    def _session_cookie(self, token: str, max_age: int) -> str:
        parts = [
            f"{SESSION_COOKIE}={token}",
            f"Max-Age={max_age}",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
        ]
        if COOKIE_SECURE:
            parts.append("Secure")
        return "; ".join(parts)

    @staticmethod
    def _public_session_user(ctx: dict) -> dict:
        return {
            "id": ctx["user_id"],
            "tenant_id": ctx["tenant_id"],
            "username": ctx["username"],
            "role": ctx["role"],
        }

    # ---------------- 路由 ---------------- #
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            with LOCK:
                return self._api_get(parsed)
        if parsed.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_error(404)
            return
        with LOCK:
            return self._api_post(parsed)

    def _api_get(self, parsed):
        ctx = self._require_session()
        if ctx is None:
            return
        if parsed.path == "/api/me":
            return self._send_json({
                "user": self._public_session_user(ctx),
                "csrf_token": ctx["csrf_token"],
                "expires_at": ctx["expires_at"],
            })
        if parsed.path == "/api/admin/users":
            if ctx["role"] != "admin":
                return self._send_json({"error": "forbidden"}, 403)
            users = get_services().auth.list_users(ctx["tenant_id"])
            return self._send_json({"tenant_id": ctx["tenant_id"], "users": users})
        if parsed.path == "/api/state":
            customer_id = (parse_qs(parsed.query).get("customer_id") or ["c1"])[0]
            agent = get_services().agent_for(ctx["tenant_id"])
            if customer_id not in agent.customers:
                return self._send_json({"error": "unknown customer"}, 400)
            return self._send_json(agent.state(customer_id))
        if parsed.path == "/api/skills":
            agent = get_services().agent_for(ctx["tenant_id"])
            return self._send_json({"skills": [s.to_dict(with_body=True) for s in agent.skills.skills]})
        self.send_error(404)

    def _api_post(self, parsed):
        try:
            return self._handle_post(parsed)
        except Exception as exc:  # 任何异常都回 JSON，别让前端拿 HTML 报错页
            print(f"[error] {type(exc).__name__}: {exc}")
            return self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def _handle_post(self, parsed):
        if parsed.path == "/api/login":
            body = self._read_json()
            tenant = str(body.get("tenant") or "").strip()
            username = str(body.get("username") or "").strip()
            password = body.get("password") or ""
            services = get_services()
            user = services.auth.authenticate(tenant, username, password)
            if user is None:
                return self._send_json({"error": "invalid tenant, username or password"}, 401)
            session = services.auth.create_session(user["id"], user["tenant_id"])
            return self._send_json(
                {
                    "user": user,
                    "csrf_token": session["csrf_token"],
                    "expires_at": session["expires_at"],
                },
                extra_headers=[("Set-Cookie", self._session_cookie(session["token"], session["max_age"]))],
            )

        ctx = self._require_session()
        if ctx is None:
            return
        if not self._require_csrf(ctx):
            return

        if parsed.path == "/api/logout":
            get_services().auth.revoke_session(self._cookie_token())
            return self._send_json(
                {"ok": True},
                extra_headers=[("Set-Cookie", self._session_cookie("", 0))],
            )

        if parsed.path == "/api/admin/users":
            if ctx["role"] != "admin":
                return self._send_json({"error": "forbidden"}, 403)
            body = self._read_json()
            username = str(body.get("username") or "").strip()
            password = body.get("password") or ""
            role = str(body.get("role") or "agent").strip()
            try:
                user = get_services().auth.create_user(ctx["tenant_id"], username, password, role)
            except DuplicateUserError as exc:
                return self._send_json({"error": str(exc)}, 409)
            except AuthValidationError as exc:
                return self._send_json({"error": str(exc)}, 400)
            return self._send_json({"user": user}, 201)

        if parsed.path not in {"/api/chat", "/api/human", "/api/human-say", "/api/reset"}:
            self.send_error(404)
            return

        body = self._read_json()
        customer_id = body.get("customer_id") or "c1"
        agent = get_services().agent_for(ctx["tenant_id"])
        if customer_id not in agent.customers:
            return self._send_json({"error": "unknown customer"}, 400)

        if parsed.path == "/api/chat":
            agent.handle(customer_id, body.get("text", ""))
            return self._send_json(agent.state(customer_id))

        if parsed.path == "/api/human":
            if body.get("on"):
                agent.tools.transfer_human(customer_id, body.get("reason") or "客服手动接管")
            else:
                session = agent.session(customer_id)
                session["status"] = "ai"
                agent.persist_session(customer_id)
                agent.push_message(customer_id, "system", "人工已恢复 AI 自动接待")
            return self._send_json(agent.state(customer_id))

        if parsed.path == "/api/human-say":
            text = (body.get("text") or "").strip()
            if text:
                agent.push_message(customer_id, "human", text)
            return self._send_json(agent.state(customer_id))

        if parsed.path == "/api/reset":
            return self._send_json(agent.reset(customer_id))


def pick_port(start: int = 8000, end: int = 8010) -> int:
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("8000-8010 端口都被占用了，请先关闭其他服务。")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    services = get_services()
    port = pick_port()
    url = f"http://127.0.0.1:{port}"
    agent = services.agent_for("t1")
    runtime = agent.runtime()

    print("=" * 60)
    print(" 企业微信 AI 智能客服助手（模拟版）")
    print(f" 地址      ：{url}")
    print(f" 生成引擎  ：{runtime['mode']}  ({runtime['model']})")
    print(f" 技能路由  ：{runtime.get('router', 'rules')}")
    print(f" 已加载技能：{', '.join(s['name'] for s in runtime['skills'])}")
    if not runtime["llm_enabled"]:
        print(" 提示      ：未检测到 LLM_API_KEY，当前为离线规则模式（功能完整可演示）")
    print(" 认证      ：多租户登录（演示租户 t1；首次启动创建 admin/agent 演示账号）")
    print(" 停止服务  ：Ctrl + C")
    print("=" * 60)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
        server.shutdown()


if __name__ == "__main__":
    main()
