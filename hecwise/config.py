"""Configuration loading: config/settings.yaml + environment overrides.

Secrets are never read from or written to settings.yaml; API keys come from the
environment (optionally populated from a local, git-ignored .env file).
"""
from __future__ import annotations

import copy
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs"
SKILLS_DIR = Path(__file__).resolve().parent / "skills" / "library"


def load_env() -> None:
    """Load .env into os.environ without overriding variables already set."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=env_path, override=False)
    except Exception:  # pragma: no cover - dotenv is a hard dependency, defensive only
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    # The C library reads TZ once at startup: re-read it so a TZ set in .env (e.g. in the Docker
    # volume) takes effect. The students' daily quotas reset at local midnight.
    if hasattr(time, "tzset"):
        time.tzset()


def _coerce(value: str, like: Any) -> Any:
    if isinstance(like, bool):
        return value.lower() in {"1", "true", "yes", "on"}
    if isinstance(like, int):
        return int(value)
    if isinstance(like, float):
        return float(value)
    return value


def _apply_env_overrides(cfg: dict) -> dict:
    prefix = "HECWISE_"
    for key, value in os.environ.items():
        if not key.startswith(prefix) or "__" not in key:
            continue
        section, _, name = key[len(prefix):].lower().partition("__")
        if section in cfg and isinstance(cfg[section], dict):
            cfg[section][name] = _coerce(value, cfg[section].get(name, value))
    return cfg


@dataclass
class Settings:
    raw: dict = field(default_factory=dict)
    data_dir: Path = DATA_DIR
    output_dir: Path = OUTPUT_DIR

    # convenience accessors -------------------------------------------------
    def section(self, name: str) -> dict:
        return self.raw.get(name, {})

    @property
    def models(self) -> dict:
        return self.section("models")

    @property
    def retrieval(self) -> dict:
        return self.section("retrieval")

    @property
    def limits(self) -> dict:
        return self.section("limits")

    @property
    def verification(self) -> dict:
        return self.section("verification")

    @property
    def embeddings(self) -> dict:
        return self.section("embeddings")

    @property
    def privacy(self) -> dict:
        return self.section("privacy")

    @property
    def web(self) -> dict:
        return self.section("web")

    @property
    def pricing(self) -> dict:
        return self.section("pricing")

    @property
    def index_path(self) -> Path:
        return self.data_dir / "index" / "hecwise.sqlite"

    @property
    def ragops_path(self) -> Path:
        return self.data_dir / "ragops.sqlite"

    @property
    def conversations_dir(self) -> Path:
        return self.data_dir / "conversations"

    def public_view(self) -> dict:
        """Configuration safe to display (contains no secrets by construction)."""
        view = copy.deepcopy(self.raw)
        view.pop("pricing", None)
        view["credentials"] = {
            "ANTHROPIC_API_KEY": "set" if os.environ.get("ANTHROPIC_API_KEY") else "missing",
            "OPENAI_API_KEY": "set" if os.environ.get("OPENAI_API_KEY") else "missing",
        }
        return view


def load_settings(path: Path | None = None, data_dir: Path | None = None) -> Settings:
    load_env()
    path = path or CONFIG_DIR / "settings.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw = _apply_env_overrides(raw)
    s = Settings(raw=raw)
    if data_dir:
        s.data_dir = Path(data_dir)
    return s
