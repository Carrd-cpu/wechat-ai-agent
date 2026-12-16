"""Minimal OpenAI-compatible chat-completions client (stdlib only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .tools import TOOL_SPECS


def chat_completion(config: dict, messages: list[dict], api_key: str) -> dict | None:
    llm = config["llm"]
    payload = {
        "model": llm["model"],
        "temperature": llm["temperature"],
        "messages": messages,
        "tools": TOOL_SPECS,
        "tool_choice": "auto",
    }
    request = urllib.request.Request(
        llm["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=llm["timeout"]) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, KeyError, json.JSONDecodeError, TimeoutError, OSError):
        return None
    return data if data.get("choices") else None
