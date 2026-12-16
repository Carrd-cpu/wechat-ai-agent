"""Filesystem locations used by the application."""

from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"
DEFAULT_SKILLS_DIR = BASE_DIR / "skills"
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
