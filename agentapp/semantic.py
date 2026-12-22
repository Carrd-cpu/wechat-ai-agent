"""Optional local BGE retrieval. Only already scoped document text enters this module."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

EMBEDDER = "bge-small-zh-v1.5"
RERANKER = "bge-reranker-base"


def _root() -> Path:
    return Path(os.environ.get("AICS_BGE_DIR", Path(__file__).resolve().parents[2] / "models"))


@lru_cache(maxsize=2)
def _load(root: Path, name: str):
    path = root / name
    if not (path / "model.safetensors").is_file():
        raise FileNotFoundError(f"Missing {path}. Run scripts/fetch_retrieval_models.py first.")
    import torch
    from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

    cls = AutoModel if name == EMBEDDER else AutoModelForSequenceClassification
    tokenizer = AutoTokenizer.from_pretrained(str(path), local_files_only=True)
    model = cls.from_pretrained(str(path), local_files_only=True, use_safetensors=True)
    if torch.cuda.is_available():
        model = model.half().to("cuda")
    return tokenizer, model.eval()


def _encode(root, texts):
    tokenizer, model = _load(root, EMBEDDER)
    import torch

    inputs = tokenizer(list(texts), padding=True, truncation=True, max_length=512,
                       return_tensors="pt").to(model.device)
    with torch.inference_mode():
        cls = model(**inputs).last_hidden_state[:, 0].float()
        return torch.nn.functional.normalize(cls, dim=1)


@lru_cache(maxsize=8)
def _documents(root, texts):
    # Content changes invalidate the key. Never cache customer questions.
    return _encode(root, texts)


def similarities(query: str, documents: list[str]) -> list[float]:
    root = _root()
    matrix = _documents(root, tuple(documents))
    vector = _encode(root, ["为这个句子生成表示以用于检索相关文章：" + query])
    return (matrix @ vector.T).flatten().tolist()


def relevance(query: str, documents: list[str]) -> list[float]:
    tokenizer, model = _load(_root(), RERANKER)
    import torch

    inputs = tokenizer([query] * len(documents), documents, padding=True, truncation=True,
                       max_length=512, return_tensors="pt").to(model.device)
    with torch.inference_mode():
        return model(**inputs).logits.float().flatten().sigmoid().tolist()
