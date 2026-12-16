"""QLoRA fine-tune Qwen3-1.7B-base for JSON skill routing.

Designed for a single 8 GB NVIDIA GPU on Windows using the environment at
G:/AI/LiteAgent/.venv (torch 2.11.0+cu128, transformers, peft, bitsandbytes).

Example:
    G:/AI/LiteAgent/.venv/Scripts/python.exe training/train_qlora.py \
        --model-dir G:/AI/models/Qwen3-1.7B-base \
        --train-file training/data/routing_train.jsonl \
        --output-dir training/outputs/LoRA-adapter-v5 \
        --epochs 1 --max-length 512

The LoRA adapter is saved to the output directory; the base model is not modified.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentapp.local_router import build_routing_prompt  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="QLoRA fine-tuning for skill routing JSON")
    parser.add_argument("--model-dir", default="G:/AI/models/Qwen3-1.7B-base")
    parser.add_argument("--train-file", default=str(ROOT / "training" / "data" / "routing_train.jsonl"))
    parser.add_argument("--output-dir", required=True, help="Output directory for the LoRA adapter (for example training/outputs/LoRA-adapter-v5)")
    parser.add_argument("--max-length", type=int, default=512)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--max-examples", type=int, default=0, help="0 = all examples")
    parser.add_argument("--max-steps", type=int, default=0, help="0 = run all epochs")
    parser.add_argument("--gradient-accumulation", type=int, default=8)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--log-steps", type=int, default=5)
    return parser.parse_args()


def load_rows(path: Path, max_examples: int = 0) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if max_examples > 0:
        rows = rows[:max_examples]
    return rows


def encode_example(tokenizer, row: dict, max_length: int) -> dict | None:
    import torch

    user_prompt = build_routing_prompt(row["input"], {"last_order_no": row.get("last_order_no") or ""})
    target = json.dumps(row["output"], ensure_ascii=False, separators=(",", ":"))
    messages = [{"role": "user", "content": user_prompt}]
    prompt_text = tokenizer.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
    )
    full_text = tokenizer.apply_chat_template(
        messages + [{"role": "assistant", "content": target}],
        tokenize=False,
        add_generation_prompt=False,
        enable_thinking=False,
    )
    if not full_text.startswith(prompt_text):
        raise ValueError(f"chat template prompt is not a prefix of full text for {row['id']}")

    prompt_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    full_ids = tokenizer(full_text, add_special_tokens=False)["input_ids"]
    if full_ids[: len(prompt_ids)] != prompt_ids:
        raise ValueError(f"tokenizer prefix mismatch for {row['id']}")

    labels = [-100] * len(prompt_ids) + full_ids[len(prompt_ids):]
    input_ids = full_ids[:max_length]
    labels = labels[:max_length]
    if all(label == -100 for label in labels):
        return None
    return {
        "input_ids": torch.tensor(input_ids, dtype=torch.long),
        "attention_mask": torch.ones(len(input_ids), dtype=torch.long),
        "labels": torch.tensor(labels, dtype=torch.long),
    }


def main() -> int:
    args = parse_args()
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    torch.manual_seed(args.seed)
    random.seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)

    model_dir = Path(args.model_dir)
    if not model_dir.is_dir():
        raise SystemExit(f"Model directory not found: {model_dir}")
    rows = load_rows(Path(args.train_file), args.max_examples)
    if not rows:
        raise SystemExit("No training rows loaded")
    print(f"training rows: {len(rows)}")

    tokenizer = AutoTokenizer.from_pretrained(str(model_dir), local_files_only=True)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    encoded = []
    skipped = 0
    for row in rows:
        item = encode_example(tokenizer, row, args.max_length)
        if item is None:
            skipped += 1
        else:
            encoded.append(item)
    print(f"encoded examples: {len(encoded)} (skipped {skipped})")

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        str(model_dir),
        quantization_config=bnb_config,
        device_map="auto",
        local_files_only=True,
        use_kernels=False,
    )
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    lora_config = LoraConfig(
        task_type="CAUSAL_LM",
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        bias="none",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_config)
    model.print_trainable_parameters()
    model.train()

    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=args.lr, weight_decay=0.0)
    grad_accum = max(1, args.gradient_accumulation)
    max_steps = args.max_steps if args.max_steps > 0 else 10**9
    started = time.perf_counter()
    global_step = 0
    micro_step = 0
    window_loss = 0.0
    window_count = 0
    optimizer.zero_grad(set_to_none=True)

    for epoch in range(args.epochs):
        random.shuffle(encoded)
        for item in encoded:
            device = next(model.parameters()).device
            batch = {k: v.unsqueeze(0).to(device) for k, v in item.items()}
            outputs = model(**batch)
            loss = outputs.loss / grad_accum
            loss.backward()
            window_loss += outputs.loss.item()
            window_count += 1
            micro_step += 1
            if micro_step % grad_accum == 0:
                torch.nn.utils.clip_grad_norm_(trainable, 1.0)
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)
                global_step += 1
                if global_step % args.log_steps == 0 or global_step == 1:
                    avg_loss = window_loss / max(1, window_count)
                    vram = torch.cuda.memory_allocated() / 1024**3 if torch.cuda.is_available() else 0.0
                    print(f"epoch={epoch + 1} step={global_step} loss={avg_loss:.4f} vram={vram:.2f}GiB")
                    window_loss = 0.0
                    window_count = 0
                if global_step >= max_steps:
                    break
        if global_step >= max_steps:
            break
    # Flush a trailing partial accumulation window.
    if micro_step % grad_accum != 0 and global_step < max_steps:
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        optimizer.step()
        global_step += 1

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(output_dir))
    tokenizer.save_pretrained(str(output_dir))
    elapsed = time.perf_counter() - started
    peak_vram = torch.cuda.max_memory_allocated() / 1024**3 if torch.cuda.is_available() else 0.0
    summary = {
        "model_dir": str(model_dir),
        "train_file": str(Path(args.train_file)),
        "examples": len(encoded),
        "skipped": skipped,
        "epochs": args.epochs,
        "max_steps": args.max_steps,
        "global_steps": global_step,
        "micro_steps": micro_step,
        "max_length": args.max_length,
        "lora_r": args.lora_r,
        "lora_alpha": args.lora_alpha,
        "learning_rate": args.lr,
        "gradient_accumulation": grad_accum,
        "elapsed_sec": round(elapsed, 2),
        "peak_vram_gib": round(peak_vram, 2),
        "output_dir": str(output_dir),
    }
    (output_dir / "training_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved adapter to {output_dir}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
