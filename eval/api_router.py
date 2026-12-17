"""OpenAI-compatible classification requests, independent of the app's tool loop."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from agentapp.local_router import LocalModelRouter, build_routing_prompt
from agentapp.routing import RoutingDecision

PROVIDERS = {
    "deepseek": ("https://api.deepseek.com/chat/completions", "DEEPSEEK_API_KEY"),
    "qwen": ("https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions", "DASHSCOPE_API_KEY"),
}


def token_counts(usage):
    """Preserve a missing cache counter so discounted prices aren't guessed."""
    if not isinstance(usage, dict):
        return None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    if any(type(v) is not int or v < 0 for v in (prompt, completion)):
        return None
    details = usage.get("prompt_tokens_details")
    cached = usage.get("prompt_cache_hit_tokens")
    if cached is None and isinstance(details, dict):
        cached = details.get("cached_tokens")
    if cached is not None and (type(cached) is not int or not 0 <= cached <= prompt):
        return None
    return {"prompt": prompt, "completion": completion, "cached": cached}


class ApiRouter:
    def __init__(self, name, model, key, timeout=45):
        self.name = name
        self.model = model
        self.key = key
        self.timeout = timeout
        self.usage = None

    def route(self, text, context=None):
        self.usage = None
        payload = {
            "model": self.model, "temperature": 0, "max_tokens": 96,
            "messages": [{"role": "user", "content": build_routing_prompt(text, context)}],
        }
        if self.name == "qwen":
            payload["enable_thinking"] = False
        elif self.model.startswith(("deepseek-flash", "deepseek-v4", "deepseek-pro")):
            payload["thinking"] = {"type": "disabled"}
        request = urllib.request.Request(
            PROVIDERS[self.name][0], data=json.dumps(payload, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
        )
        request.add_unredirected_header("Authorization", f"Bearer {self.key}")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.load(response)
            self.usage = token_counts(data.get("usage"))
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise ValueError("truncated")
            raw = choice["message"]["content"]
            if not isinstance(raw, str):
                raise ValueError("missing content")
            decision = LocalModelRouter._parse(raw)
            decision.source = self.name
            return decision
        except urllib.error.HTTPError as exc:
            error = f"http_{exc.code}"
        except OSError as exc:
            error = f"network_error:{type(exc).__name__}"
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            error = "parse_error:invalid_response"
        return RoutingDecision(skill=None, source=self.name, error=error)
