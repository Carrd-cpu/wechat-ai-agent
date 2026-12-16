from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import server as server_module


@pytest.fixture
def live_server(agent, monkeypatch):
    # `server` is imported as a module; swap its global agent for the isolated one.
    monkeypatch.setattr(server_module, "AGENT", agent)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_module.Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def _request(url, data=None, headers=None):
    payload = None
    headers = dict(headers or {})
    if data is not None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_api_requires_workspace_token(live_server, monkeypatch):
    monkeypatch.setenv("WORKSPACE_TOKEN", "secret-token")
    base = live_server

    status, body = _request(f"{base}/api/state?customer_id=c1")
    assert status == 401
    assert body["error"] == "unauthorized"

    status, body = _request(
        f"{base}/api/state?customer_id=c1",
        headers={"X-Workspace-Token": "secret-token"},
    )
    assert status == 200
    assert body["session"]["customer_id"] == "c1"

    status, _ = _request(f"{base}/api/skills?token=secret-token")
    assert status == 200

    # The browser front-end sends the token as a header for POST requests too.
    status, body = _request(
        f"{base}/api/chat",
        data={"customer_id": "c1", "text": "你好"},
        headers={"X-Workspace-Token": "secret-token"},
    )
    assert status == 200
    assert any(m["role"] == "agent" for m in body["session"]["messages"])


def test_local_demo_works_without_token_on_localhost(live_server, monkeypatch):
    monkeypatch.delenv("WORKSPACE_TOKEN", raising=False)
    status, body = _request(f"{live_server}/api/state?customer_id=c1")
    assert status == 200
    assert body["customer"]["id"] == "c1"


def test_api_rejects_unknown_customer(live_server, monkeypatch):
    monkeypatch.delenv("WORKSPACE_TOKEN", raising=False)
    status, body = _request(
        f"{live_server}/api/chat",
        data={"customer_id": "c999", "text": "你好"},
    )
    assert status == 400
    assert body["error"] == "unknown customer"

    status, body = _request(f"{live_server}/api/state?customer_id=c999")
    assert status == 400
    assert body["error"] == "unknown customer"
