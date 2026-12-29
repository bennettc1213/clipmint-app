"""Persistent configuration, provider credentials, channel profiles, and paths."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .models import BrandKit, ChannelProfile, NvencConfig, RenderTarget

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CLIPMINT_DATA_DIR", ROOT_DIR / "data"))
PROJECTS_DIR = DATA_DIR / "projects"
ASSETS_DIR = DATA_DIR / "assets"
UPLOADS_DIR = DATA_DIR / "uploads"
CACHE_DIR = DATA_DIR / "cache"
DOWNLOADS_DIR = DATA_DIR / "downloads"
SETTINGS_FILE = DATA_DIR / "settings.json"

for _d in (DATA_DIR, PROJECTS_DIR, ASSETS_DIR, UPLOADS_DIR, CACHE_DIR, DOWNLOADS_DIR):
    _d.mkdir(parents=True, exist_ok=True)
for _sub in ("music", "sounds", "reactions/funny", "reactions/scared", "reactions/hype", "reactions/fail", "reactions/shock", "logos", "broll"):
    (ASSETS_DIR / _sub).mkdir(parents=True, exist_ok=True)


class ProviderConfig(BaseModel):
    enabled: bool = False
    api_key: str = ""
    extra_keys: list[str] = Field(default_factory=list)  # Gemini / multi-key rotation
    model: str = ""
    base_url: str = ""
    daily_limit: int = 0
    daily_used: int = 0
    last_reset_day: str = ""


class AntigravityConfig(BaseModel):
    mode: Literal["auto", "cli", "sdk", "handoff"] = "auto"
    model: str = ""
    cli_path: str = "agy"
    enable_mcp_tools: bool = True
    use_vision_judge: bool = True


class ColabConfig(BaseModel):
    enabled: bool = True
    auth_mode: Literal["oauth2", "adc"] = "adc"
    session_name: str = "clipmint-t4"
    accelerator: Literal["T4", "L4", "A100", "CPU"] = "T4"
    high_mem: bool = False
    session_mode: Literal["warm", "ephemeral"] = "warm"
    auto_stop_idle_min: int = Field(default=15, ge=2, le=120)
    mount_drive: bool = False
    drive_work_dir: str = "/content/drive/MyDrive/ClipMintStudio"
    public_api: bool = False
    download_on_colab: bool = True


class AppSettings(BaseModel):
    theme: Literal["system", "dark", "light"] = "dark"
    ui_language: str = "en"
    default_render_target: RenderTarget = "colab_t4"
    default_quality: Literal["draft", "balanced", "t4_ultra", "archival"] = "t4_ultra"
    active_profile_id: str = "default"
    ai_order: list[str] = Field(
        default_factory=lambda: ["antigravity", "gemini", "groq", "openrouter", "ollama", "custom", "openai", "anthropic"]
    )
    strict_provider: bool = False  # If True, do not fall back to another cloud provider
    antigravity: AntigravityConfig = Field(default_factory=AntigravityConfig)
    providers: dict[str, ProviderConfig] = Field(
        default_factory=lambda: {
            "gemini": ProviderConfig(model="gemini-2.5-flash"),
            "groq": ProviderConfig(model="llama-3.3-70b-versatile", base_url="https://api.groq.com/openai/v1"),
            "openrouter": ProviderConfig(model="openrouter/auto", base_url="https://openrouter.ai/api/v1"),
            "ollama": ProviderConfig(model="qwen3:8b", base_url="http://127.0.0.1:11434"),
            "custom": ProviderConfig(model="", base_url=""),
            "openai": ProviderConfig(model="gpt-4o-mini", base_url="https://api.openai.com/v1"),
            "anthropic": ProviderConfig(model="claude-sonnet-4-20250514", base_url="https://api.anthropic.com/v1"),
        }
    )
    colab: ColabConfig = Field(default_factory=ColabConfig)
    nvenc: NvencConfig = Field(default_factory=NvencConfig)
    pexels_key: str = ""
    pixabay_key: str = ""
    profiles: list[ChannelProfile] = Field(default_factory=lambda: [ChannelProfile()])
    brands: list[BrandKit] = Field(default_factory=list)
    chunk_chars: int = Field(default=14000, ge=4000, le=60000)


_LOCK = threading.Lock()


def load_settings() -> AppSettings:
    with _LOCK:
        if SETTINGS_FILE.exists():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                return AppSettings.model_validate(raw)
            except Exception:
                pass
        s = AppSettings()
        _write_settings_unlocked(s)
        return s


def _write_settings_unlocked(s: AppSettings) -> None:
    tmp = SETTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(s.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)


def save_settings(s: AppSettings) -> AppSettings:
    with _LOCK:
        _write_settings_unlocked(s)
    return s


def mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "*" * len(val)
    return f"{val[:4]}…{val[-4:]}"


def public_settings_dict(s: AppSettings) -> dict[str, Any]:
    """Return settings JSON with secrets masked for safe UI display."""
    d = s.model_dump()
    for pname, pcfg in d["providers"].items():
        pcfg["has_key"] = bool(pcfg.get("api_key"))
        pcfg["api_key"] = mask_secret(pcfg.get("api_key", ""))
        pcfg["extra_key_count"] = len(pcfg.get("extra_keys", []))
        pcfg["extra_keys"] = [mask_secret(k) for k in pcfg.get("extra_keys", [])]
    d["has_pexels_key"] = bool(d.get("pexels_key"))
    d["has_pixabay_key"] = bool(d.get("pixabay_key"))
    d["pexels_key"] = mask_secret(d.get("pexels_key", ""))
    d["pixabay_key"] = mask_secret(d.get("pixabay_key", ""))
    return d


def profile_assets_dir(profile_id: str) -> Path:
    safe = "".join(ch for ch in profile_id if ch.isalnum() or ch in "-_") or "default"
    base = ASSETS_DIR if safe == "default" else (ASSETS_DIR / "profiles" / safe)
    for sub in ("music", "sounds", "reactions/funny", "reactions/scared", "reactions/hype", "reactions/fail", "reactions/shock", "logos", "broll"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base
