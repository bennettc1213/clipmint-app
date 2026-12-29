"""Optional Stock B-roll search & download via Pexels or Pixabay APIs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from ..config import ASSETS_DIR, load_settings


def search_stock_broll(query: str, count: int = 6) -> list[dict[str, Any]]:
    s = load_settings()
    q = query.strip()
    if not q:
        return []
    results: list[dict[str, Any]] = []
    if s.pexels_key:
        try:
            with httpx.Client(timeout=15.0) as client:
                r = client.get(
                    "https://api.pexels.com/videos/search",
                    params={"query": q, "per_page": count, "orientation": "portrait"},
                    headers={"Authorization": s.pexels_key},
                )
                if r.status_code == 200:
                    for v in r.json().get("videos", []):
                        files = sorted(v.get("video_files", []), key=lambda f: abs((f.get("width") or 0) - 720))
                        if files:
                            results.append({
                                "source": "pexels",
                                "id": f"px_{v['id']}",
                                "title": q,
                                "duration": v.get("duration", 0),
                                "thumbnail": v.get("image", ""),
                                "download_url": files[0].get("link", ""),
                            })
        except Exception:
            pass

    if not results and s.pixabay_key:
        try:
            with httpx.Client(timeout=15.0) as client:
                r = client.get(
                    "https://pixabay.com/api/videos/",
                    params={"key": s.pixabay_key, "q": q, "per_page": count},
                )
                if r.status_code == 200:
                    for h in r.json().get("hits", []):
                        vid = (h.get("videos") or {}).get("medium") or (h.get("videos") or {}).get("small")
                        if vid and vid.get("url"):
                            results.append({
                                "source": "pixabay",
                                "id": f"pb_{h['id']}",
                                "title": h.get("tags", q),
                                "duration": h.get("duration", 0),
                                "thumbnail": vid.get("thumbnail", ""),
                                "download_url": vid.get("url", ""),
                            })
        except Exception:
            pass
    return results


def download_broll_asset(download_url: str, filename: str) -> Path:
    safe = "".join(c for c in filename if c.isalnum() or c in "._-") or "broll.mp4"
    dest = ASSETS_DIR / "broll" / safe
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        with client.stream("GET", download_url) as r:
            r.raise_for_status()
            with dest.open("wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
    return dest
