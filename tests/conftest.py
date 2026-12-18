"""Shared test fixtures: isolated data dirs so tests never touch demo state."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import CustomerServiceAgent  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_default_router(monkeypatch):
    monkeypatch.delenv("AICS_ROUTER", raising=False)


@pytest.fixture
def agent(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for name in ("customers.json", "orders.json", "knowledge.json"):
        shutil.copy(ROOT / "data" / name, data_dir / name)
    return CustomerServiceAgent(data_dir=data_dir)
