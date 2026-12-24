"""On-disk project, clip, transcript, post-plan, and asset storage."""
from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path
from typing import Optional

from .config import DATA_DIR, PROJECTS_DIR, profile_assets_dir
from .models import PostPlanItem, Project, WordTiming

_LOCK = threading.Lock()
POST_PLAN_FILE = DATA_DIR / "post_plan.json"


def project_dir(project_id: str) -> Path:
    safe = "".join(c for c in project_id if c.isalnum() or c in "-_")
    return PROJECTS_DIR / safe


def project_file(project_id: str) -> Path:
    return project_dir(project_id) / "project.json"


def project_outputs_dir(project_id: str) -> Path:
    d = project_dir(project_id) / "outputs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_project(proj: Project) -> Project:
    proj.updated_at = time.time()
    d = project_dir(proj.id)
    d.mkdir(parents=True, exist_ok=True)
    target = d / "project.json"
    tmp = d / "project.json.tmp"
    with _LOCK:
        tmp.write_text(proj.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(target)
    return proj


def load_project(project_id: str) -> Optional[Project]:
    p = project_file(project_id)
    if not p.exists():
        return None
    try:
        return Project.model_validate_json(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_projects() -> list[Project]:
    out: list[Project] = []
    if not PROJECTS_DIR.exists():
        return out
    for d in PROJECTS_DIR.iterdir():
        pf = d / "project.json"
        if d.is_dir() and pf.exists():
            try:
                out.append(Project.model_validate_json(pf.read_text(encoding="utf-8")))
            except Exception:
                continue
    out.sort(key=lambda p: p.updated_at, reverse=True)
    return out


def delete_project(project_id: str) -> bool:
    d = project_dir(project_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
        return True
    return False


def flatten_words(proj: Project) -> list[WordTiming]:
    out: list[WordTiming] = []
    for sg in proj.transcript:
        out.extend(sg.words)
    return out


def load_post_plan() -> list[PostPlanItem]:
    if not POST_PLAN_FILE.exists():
        return []
    try:
        raw = json.loads(POST_PLAN_FILE.read_text(encoding="utf-8"))
        return [PostPlanItem.model_validate(x) for x in raw]
    except Exception:
        return []


def save_post_plan(items: list[PostPlanItem]) -> list[PostPlanItem]:
    with _LOCK:
        tmp = POST_PLAN_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps([i.model_dump() for i in items], indent=2), encoding="utf-8")
        tmp.replace(POST_PLAN_FILE)
    return items


def list_profile_assets(profile_id: str) -> dict[str, list[dict[str, object]]]:
    base = profile_assets_dir(profile_id)
    res: dict[str, list[dict[str, object]]] = {"music": [], "sounds": [], "logos": [], "broll": [], "reactions": []}
    for cat in ("music", "sounds", "logos", "broll"):
        d = base / cat
        if d.exists():
            res[cat] = [
                {"name": p.name, "path": str(p), "size_kb": round(p.stat().st_size / 1024, 1)}
                for p in sorted(d.iterdir())
                if p.is_file()
            ]
    rdir = base / "reactions"
    if rdir.exists():
        for mood_d in sorted(rdir.iterdir()):
            if mood_d.is_dir():
                for p in sorted(mood_d.iterdir()):
                    if p.is_file():
                        res["reactions"].append(
                            {"mood": mood_d.name, "name": p.name, "path": str(p), "size_kb": round(p.stat().st_size / 1024, 1)}
                        )
    return res


def disk_usage_summary() -> dict[str, float]:
    def _mb(path: Path) -> float:
        if not path.exists():
            return 0.0
        total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
        return round(total / (1024 * 1024), 2)

    return {
        "projects_mb": _mb(PROJECTS_DIR),
        "total_data_mb": _mb(DATA_DIR),
    }
