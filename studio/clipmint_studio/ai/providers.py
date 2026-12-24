"""Unified AI Gateway: Google Antigravity (CLI / SDK / Handoff) + Multi-Provider Fallback Ladder.

Order (configurable): Antigravity -> Gemini (multi-key) -> Groq -> OpenRouter -> Ollama -> Custom -> OpenAI -> Anthropic.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from datetime import date
from typing import Any, Optional

import httpx

from ..config import AppSettings, load_settings, save_settings

PROVIDER_META: dict[str, dict[str, str]] = {
    "antigravity": {"name": "Google Antigravity", "tier": "Integrated (CLI / SDK / Handoff)", "url": "https://antigravity.google/docs/cli/reference"},
    "gemini":      {"name": "Google Gemini", "tier": "Free tier + multi-key rotation", "url": "https://aistudio.google.com/apikey"},
    "groq":        {"name": "Groq", "tier": "Free tier (ultra fast)", "url": "https://console.groq.com/keys"},
    "openrouter":  {"name": "OpenRouter", "tier": "Free & paid models", "url": "https://openrouter.ai/keys"},
    "ollama":      {"name": "Ollama (Local)", "tier": "100% private & free", "url": "https://ollama.com/download"},
    "custom":      {"name": "Custom OpenAI-Compatible", "tier": "Self-hosted / DeepSeek / vLLM", "url": ""},
    "openai":      {"name": "OpenAI", "tier": "Paid per use", "url": "https://platform.openai.com/api-keys"},
    "anthropic":   {"name": "Anthropic Claude", "tier": "Paid per use", "url": "https://console.anthropic.com/settings/keys"},
}


class QuotaExhaustedError(RuntimeError):
    pass


def classify_api_key(key: str) -> str:
    """Detect provider from API key prefix (for inline key-swap recovery)."""
    k = key.strip()
    if k.startswith("AIza"):
        return "gemini"
    if k.startswith("gsk_"):
        return "groq"
    if k.startswith("sk-or-"):
        return "openrouter"
    if k.startswith("sk-ant-"):
        return "anthropic"
    if k.startswith("sk-"):
        return "openai"
    return "custom"


def detect_antigravity_status(cli_path: str = "agy") -> dict[str, Any]:
    agy_bin = shutil.which(cli_path) or shutil.which("agy")
    sdk_ok = False
    try:
        import google.antigravity  # noqa: F401
        sdk_ok = True
    except Exception:
        pass
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    return {
        "cli_available": bool(agy_bin),
        "cli_path": agy_bin or "",
        "sdk_available": sdk_ok,
        "language_server_connected": bool(ls_addr),
        "conversation_id": conv_id,
        "handoff_available": True,
        "recommended_mode": "cli" if agy_bin else ("sdk" if sdk_ok else "handoff"),
    }


def extract_json_payload(text: str) -> Any:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw).strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    starts = [i for i in (raw.find("{"), raw.find("[")) if i >= 0]
    if starts:
        a = min(starts)
        b = max(raw.rfind("}"), raw.rfind("]"))
        if b > a:
            return json.loads(raw[a : b + 1])
    raise ValueError("AI response did not contain valid JSON.")


def _call_antigravity_cli(prompt: str, settings: AppSettings) -> str:
    cli = shutil.which(settings.antigravity.cli_path) or shutil.which("agy")
    if not cli:
        raise RuntimeError("Antigravity CLI (`agy`) is not installed or not on PATH.")
    cmd = [cli, "-p", prompt, "--output-format", "json"]
    if settings.antigravity.model:
        cmd += ["--model", settings.antigravity.model]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True, timeout=180)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        if any(tok in err.lower() for tok in ("quota", "rate limit", "429")):
            raise QuotaExhaustedError(f"Antigravity CLI quota/rate limit: {err[:240]}")
        raise RuntimeError(f"Antigravity CLI error ({proc.returncode}): {err[:300]}")
    out = (proc.stdout or "").strip()
    # `agy --output-format json` wraps response in a JSON envelope; unwrap if present
    try:
        env = json.loads(out)
        if isinstance(env, dict):
            for k in ("response", "text", "result", "content", "output"):
                if k in env and isinstance(env[k], str):
                    return env[k]
    except Exception:
        pass
    return out


async def _call_antigravity_sdk_async(prompt: str, settings: AppSettings) -> str:
    from google.antigravity import Agent, LocalAgentConfig  # type: ignore

    cfg = LocalAgentConfig(
        system_instructions="You are ClipMint Studio's viral video editor AI. Reply strictly with valid JSON only.",
    )
    async with Agent(cfg) as agent:
        resp = await agent.chat(prompt)
        chunks: list[str] = []
        async for tok in resp:
            chunks.append(tok)
        return "".join(chunks)


def _call_antigravity(prompt: str, settings: AppSettings) -> str:
    mode = settings.antigravity.mode
    st = detect_antigravity_status(settings.antigravity.cli_path)
    if mode == "handoff":
        raise RuntimeError("Antigravity is in manual Handoff mode (export JSON bundle from AI & Antigravity hub).")
    if mode in ("auto", "cli") and st["cli_available"]:
        return _call_antigravity_cli(prompt, settings)
    if mode in ("auto", "sdk") and st["sdk_available"]:
        if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            raise RuntimeError("Antigravity SDK needs GEMINI_API_KEY or GCP credentials; falling back or use Handoff mode.")
        return asyncio.run(asyncio.wait_for(_call_antigravity_sdk_async(prompt, settings), timeout=45.0))
    raise RuntimeError("Neither `agy` CLI nor `google-antigravity` Python SDK is available. Use Handoff mode or configure an API provider.")


def _call_openai_compat(base_url: str, api_key: str, model: str, prompt: str, json_mode: bool = True, timeout: float = 90.0) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.35,
        "messages": [
            {"role": "system", "content": "You are a viral short-form video strategist. Reply with valid JSON only." if json_mode else "You are a helpful viral video editing assistant."},
            {"role": "user", "content": prompt},
        ],
    }
    if json_mode and any(x in base_url for x in ("openai.com", "groq.com", "googleapis.com")):
        payload["response_format"] = {"type": "json_object"}
    with httpx.Client(timeout=timeout) as client:
        r = client.post(url, headers=headers, json=payload)
        if r.status_code == 429 or "quota" in r.text.lower():
            raise QuotaExhaustedError(f"Rate/quota limit ({r.status_code}) from {base_url}")
        if r.status_code >= 400:
            raise RuntimeError(f"Provider error {r.status_code}: {r.text[:260]}")
        data = r.json()
        return str(data["choices"][0]["message"]["content"] or "")


def _call_gemini(api_key: str, model: str, prompt: str, json_mode: bool = True) -> str:
    base = "https://generativelanguage.googleapis.com/v1beta/openai"
    return _call_openai_compat(base, api_key, model or "gemini-2.5-flash", prompt, json_mode=json_mode)


def _call_anthropic(api_key: str, model: str, prompt: str, json_mode: bool = True) -> str:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model or "claude-sonnet-4-20250514",
        "max_tokens": 4096,
        "system": "Reply with valid JSON only." if json_mode else "You are a viral video editing assistant.",
        "messages": [{"role": "user", "content": prompt}],
    }
    with httpx.Client(timeout=90.0) as client:
        r = client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        if r.status_code == 429:
            raise QuotaExhaustedError("Anthropic rate limit (429)")
        if r.status_code >= 400:
            raise RuntimeError(f"Anthropic error {r.status_code}: {r.text[:260]}")
        data = r.json()
        return "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text")


def _call_ollama(base_url: str, model: str, prompt: str, json_mode: bool = True) -> str:
    url = (base_url or "http://127.0.0.1:11434").rstrip("/") + "/api/generate"
    payload = {
        "model": model or "qwen3:8b",
        "prompt": ("Reply strictly with valid JSON only.\n\n" + prompt) if json_mode else prompt,
        "stream": False,
    }
    if json_mode:
        payload["format"] = "json"
    with httpx.Client(timeout=180.0) as client:
        r = client.post(url, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"Ollama error {r.status_code}: {r.text[:260]}")
        return str(r.json().get("response", ""))


def _record_usage(settings: AppSettings, provider: str) -> None:
    if provider not in settings.providers:
        return
    p = settings.providers[provider]
    today = date.today().isoformat()
    if p.last_reset_day != today:
        p.daily_used = 0
        p.last_reset_day = today
    p.daily_used += 1
    save_settings(settings)


def list_provider_models(provider: str, api_key: str = "", base_url: str = "") -> list[str]:
    if provider == "antigravity":
        return ["default", "gemini-2.5-pro", "gemini-2.5-flash", "flash", "pro"]
    if provider == "ollama":
        url = (base_url or "http://127.0.0.1:11434").rstrip("/") + "/api/tags"
        with httpx.Client(timeout=8.0) as client:
            r = client.get(url)
            r.raise_for_status()
            return sorted(str(m.get("name", "")) for m in (r.json().get("models") or []) if m.get("name"))
    if provider == "anthropic":
        return ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022", "claude-3-7-sonnet-20250219"]

    base_map = {
        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
        "groq": "https://api.groq.com/openai/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "openai": "https://api.openai.com/v1",
        "custom": base_url.rstrip("/"),
    }
    b = base_url.rstrip("/") or base_map.get(provider, "")
    if not b:
        raise RuntimeError("Base URL is required for custom provider.")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    with httpx.Client(timeout=15.0) as client:
        r = client.get(b + "/models", headers=headers)
        r.raise_for_status()
        data = r.json()
        models = [str(m.get("id") or m.get("name") or "").replace("models/", "") for m in (data.get("data") or data.get("models") or [])]
        return sorted(set(m for m in models if m))


def generate_text(
    prompt: str,
    json_mode: bool = True,
    settings: Optional[AppSettings] = None,
    preferred_provider: Optional[str] = None,
) -> tuple[str, str]:
    """Run prompt through the configured fallback ladder. Returns (response_text, provider_used)."""
    settings = settings or load_settings()
    order = [preferred_provider] if preferred_provider else list(settings.ai_order)
    if preferred_provider and not settings.strict_provider:
        order.extend(p for p in settings.ai_order if p != preferred_provider)

    errors: list[str] = []
    for prov in order:
        if prov == "antigravity":
            st = detect_antigravity_status(settings.antigravity.cli_path)
            if settings.antigravity.mode != "handoff" and (st["cli_available"] or st["sdk_available"]):
                try:
                    return _call_antigravity(prompt, settings), "antigravity"
                except Exception as e:
                    errors.append(f"antigravity: {e}")
                    if settings.strict_provider:
                        break
            continue

        cfg = settings.providers.get(prov)
        if not cfg or not cfg.enabled:
            continue
        today = date.today().isoformat()
        used = cfg.daily_used if cfg.last_reset_day == today else 0
        if cfg.daily_limit > 0 and used >= cfg.daily_limit:
            errors.append(f"{prov}: daily limit reached ({used}/{cfg.daily_limit})")
            continue

        if prov == "ollama":
            try:
                txt = _call_ollama(cfg.base_url, cfg.model, prompt, json_mode=json_mode)
                _record_usage(settings, prov)
                return txt, "ollama"
            except Exception as e:
                errors.append(f"ollama: {e}")
                if settings.strict_provider:
                    break
                continue

        keys = [k for k in ([cfg.api_key] + list(cfg.extra_keys)) if k.strip()]
        if not keys and prov != "custom":
            continue
        if not keys:
            keys = [""]

        for ki, key in enumerate(keys):
            try:
                if prov == "gemini":
                    txt = _call_gemini(key, cfg.model, prompt, json_mode=json_mode)
                elif prov == "anthropic":
                    txt = _call_anthropic(key, cfg.model, prompt, json_mode=json_mode)
                else:
                    base = cfg.base_url or PROVIDER_META.get(prov, {}).get("base", "")
                    if prov == "groq" and not base:
                        base = "https://api.groq.com/openai/v1"
                    elif prov == "openrouter" and not base:
                        base = "https://openrouter.ai/api/v1"
                    elif prov == "openai" and not base:
                        base = "https://api.openai.com/v1"
                    txt = _call_openai_compat(base, key, cfg.model, prompt, json_mode=json_mode)
                _record_usage(settings, prov)
                label = f"{prov}#{ki + 1}" if len(keys) > 1 else prov
                return txt, label
            except QuotaExhaustedError as e:
                errors.append(f"{prov} (key {ki + 1}): {e}")
                continue  # try next spare key before switching providers
            except Exception as e:
                errors.append(f"{prov}: {e}")
                break
        if settings.strict_provider:
            break

    raise RuntimeError("No AI provider succeeded. " + " | ".join(errors[:4]))


def generate_json(prompt: str, settings: Optional[AppSettings] = None, preferred_provider: Optional[str] = None) -> tuple[Any, str]:
    txt, used = generate_text(prompt, json_mode=True, settings=settings, preferred_provider=preferred_provider)
    return extract_json_payload(txt), used


def active_ai_summary(settings: Optional[AppSettings] = None) -> dict[str, Any]:
    s = settings or load_settings()
    ag = detect_antigravity_status(s.antigravity.cli_path)
    enabled: list[str] = []
    if s.antigravity.mode != "handoff" and (ag["cli_available"] or ag["sdk_available"]):
        enabled.append("antigravity")
    for p in s.ai_order:
        if p == "antigravity":
            continue
        cfg = s.providers.get(p)
        if cfg and cfg.enabled and (p == "ollama" or cfg.api_key or cfg.extra_keys or p == "custom"):
            enabled.append(p)
    return {
        "primary": enabled[0] if enabled else "offline",
        "enabled_providers": enabled,
        "antigravity": ag,
        "handoff_ready": True,
    }
