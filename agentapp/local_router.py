"""Local Qwen3 classifier for skill routing and order-number extraction.

This module is optional: the default demo stays dependency-free with
`RuleRouter`. Importing `transformers` / `torch` happens only when this router is
used. It is intended for local evaluation and for projects that install the
`requirements-training.txt` environment (see G:/AI/LiteAgent).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .routing import RoutingDecision, RuleRouter

ROUTABLE_SKILLS = ("order-query", "after-sales", "product-consult", "human-handoff")


def build_routing_prompt(text: str, context: dict | None = None, skills=None) -> str:
    context = context or {}
    last_order_no = context.get("last_order_no") or "无"
    skill_lines = []
    if skills is not None:
        for skill in skills.skills:
            skill_lines.append(f"- {skill.name}（{skill.title}）：{skill.description}")
    else:
        skill_lines = [
            "- order-query（订单查询）：查询订单状态、部署/交付进度、上线时间、排期、单号、物流。",
            "- after-sales（售后与工单）：处理故障、报错、打不开、用不了、答错、退款、创建工单。",
            "- product-consult（产品与价格咨询）：回答功能、价格、收费、接入渠道、部署、安全、发票、试用等售前问题。",
            "- human-handoff（人工接管）：用户明确要人工、真人、客服电话、投诉、找负责人/领导/老板、举报或法律问题。",
        ]
    return (
        "你是企业客服系统的技能路由器。根据用户输入和已知上下文，只输出一个 JSON 对象，不要输出解释或 markdown。\n"
        "可选 skill 只能取以下值之一，或 null（普通问候、闲聊、与业务无关或无法归类时用 null）：\n"
        + "\n".join(skill_lines)
        + "\n\n输出格式：{\"skill\": \"order-query\" 或 null, \"order_no\": \"订单号或 null\", \"need_clarify\": false}\n"
        "要求：\n"
        "1. 用户明确表达某个领域诉求时选择对应 skill；不要被单个无关词干扰。\n"
        "2. order_no 只在用户输入中明确出现订单号时填写（大写），否则为 null。\n"
        "3. 用户表达“不用转人工”“不要人工”等否定语义时，不要选择 human-handoff。\n"
        "4. 只说输出 JSON，不要多余文本。\n"
        "5. 如果上下文提供了上一轮订单号，它只用于理解追问，不要凭空写入 order_no 字段。\n\n"
        f"上一轮订单号：{last_order_no}\n"
        f"用户输入：{text}\n"
        "JSON："
    )


class LocalModelRouter:
    """Run local Qwen3-1.7B-base in 4-bit mode and parse a JSON routing decision."""

    name = "local_llm"

    def __init__(
        self,
        model_dir: str | Path,
        max_new_tokens: int = 96,
        fallback_router=None,
        adapter_dir: str | Path | None = None,
    ):
        self.model_dir = Path(model_dir)
        self.max_new_tokens = max_new_tokens
        self.fallback_router = fallback_router
        self.adapter_dir = Path(adapter_dir) if adapter_dir else None
        self._tokenizer = None
        self._model = None

    def _load(self):
        if self._model is not None:
            return
        if not self.model_dir.is_dir():
            raise RuntimeError(f"Model directory not found: {self.model_dir}")
        if self.adapter_dir is not None and not (self.adapter_dir / "adapter_config.json").is_file():
            raise RuntimeError(f"Adapter config not found: {self.adapter_dir}")
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        except ImportError as exc:  # pragma: no cover - depends on optional env
            raise RuntimeError(
                "LocalModelRouter requires torch and transformers. "
                "Use the G:/AI/LiteAgent/.venv environment."
            ) from exc
        bnb_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
        )
        self._tokenizer = AutoTokenizer.from_pretrained(str(self.model_dir), local_files_only=True)
        # Publish the model only after adapter loading succeeds. Otherwise a failed
        # first request could silently use the unadapted model on the next turn.
        model = AutoModelForCausalLM.from_pretrained(
            str(self.model_dir),
            quantization_config=bnb_config,
            device_map="auto",
            local_files_only=True,
            use_kernels=False,
        )
        if self.adapter_dir is not None:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, str(self.adapter_dir), local_files_only=True)
        model.eval()
        self._model = model

    def route(self, text: str, context: dict | None = None) -> RoutingDecision:
        self._load()
        import torch

        prompt = build_routing_prompt(text, context)
        chat = self._tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        inputs = self._tokenizer(chat, return_tensors="pt").to(self._model.device)
        input_len = inputs["input_ids"].shape[1]
        with torch.no_grad():
            output = self._model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
            )
        raw = self._tokenizer.decode(output[0][input_len:], skip_special_tokens=True).strip()
        try:
            decision = self._parse(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            if self.fallback_router is not None:
                decision = self.fallback_router.route(text, context)
                decision.source = "local_llm_fallback"
                decision.note = f"parse_error: {exc}"
            else:
                decision = RoutingDecision(
                    skill=None,
                    source="local_llm",
                    raw=raw,
                    error=f"parse_error: {exc}",
                    note=raw[:160],
                )
        return decision

    @staticmethod
    def _parse(raw: str) -> RoutingDecision:
        cleaned = raw.strip()
        # Some models wrap JSON in markdown fences despite instructions.
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise ValueError("no JSON object in model output")
        data = json.loads(match.group(0))
        if not isinstance(data, dict):
            raise ValueError("JSON root is not an object")
        skill = data.get("skill")
        if skill in ("", "null", "none", "None"):
            skill = None
        if skill is not None and skill not in ROUTABLE_SKILLS:
            raise ValueError(f"unknown skill: {skill!r}")
        order_no = data.get("order_no")
        if order_no in ("", "null", "none", "None"):
            order_no = None
        if order_no is not None:
            order_no = str(order_no).strip().upper()
            if not re.fullmatch(r"[A-Z]{2}\d{9,}", order_no):
                order_no = None
        return RoutingDecision(
            skill=skill,
            order_no=order_no,
            need_clarify=bool(data.get("need_clarify", False)),
            source="local_llm",
            raw=raw,
        )
