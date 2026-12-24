"""Tests for FastAPI endpoints and Colab CLI non-blocking manager & bundle builder."""
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from clipmint_studio.ai.providers import classify_api_key, extract_json_payload
from clipmint_studio.colab.manager import COLAB
from clipmint_studio.main import app


def test_api_smoke():
    client = TestClient(app)
    r = client.get("/api/system")
    assert r.status_code == 200
    data = r.json()
    assert "local" in data and "colab" in data and "ai" in data
    assert data["local"]["ffmpeg"] is True
    assert data["local"]["libass"] is True

    rp = client.post("/api/prompt/parse", json={"prompt": "3 podcast clips around 40s, neon captions"})
    assert rp.status_code == 200
    assert rp.json()["num_clips"] == 3
    assert rp.json()["caption_style"] == "neon"

    # Web root serves Studio HTML
    rh = client.get("/")
    assert rh.status_code == 200
    assert "ClipMint Studio" in rh.text


def test_colab_bundle_and_nonblocking_probe(tmp_path: Path):
    zpath = tmp_path / "bundle.zip"
    COLAB.build_worker_bundle({"action": "render", "clips": []}, zpath)
    assert zpath.exists()
    with zipfile.ZipFile(zpath) as zf:
        names = set(zf.namelist())
        assert "worker.py" in names
        assert "job_spec.json" in names
        assert "clipmint_studio/engine/renderer.py" in names
        assert "clipmint_studio/models.py" in names

    # Non-blocking auth probe returns cleanly without hanging on OAuth prompt
    st = COLAB.probe_status()
    assert st["installed"] is True
    assert "authenticated" in st


def test_ai_helpers():
    assert classify_api_key("AIzaSyDummy123") == "gemini"
    assert classify_api_key("gsk_abc") == "groq"
    assert classify_api_key("sk-or-v1-xyz") == "openrouter"
    assert classify_api_key("sk-ant-api03") == "anthropic"
    assert classify_api_key("sk-proj-123") == "openai"
    parsed = extract_json_payload('```json\n{"clips":[{"start":1,"end":5}]}\n```')
    assert parsed["clips"][0]["end"] == 5
