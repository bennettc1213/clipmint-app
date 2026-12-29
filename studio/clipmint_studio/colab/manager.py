"""Non-blocking Google Colab CLI 0.8.1 session orchestrator & T4 GPU render dispatcher.

Design guarantees:
- NEVER hangs on interactive OAuth prompts (passes stdin=DEVNULL + detects auth prompt output).
- Supports BOTH Warm Reusable Sessions (cached kernel + Whisper/CUDA libs stay hot!) and Ephemeral `colab run` jobs.
- Bundles our shared pure-Python `engine/` + `colab/worker.py` + `models.py` + `job_spec.json` (~150KB zip).
- Streams structured `@@CLIPMINT@@{...}` progress events directly into UI SSE streams.
- Includes idle auto-stop timer & explicit one-click Stop so compute units are never wasted.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

from ..config import ColabConfig, load_settings

MARKER = "@@CLIPMINT@@"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
ROOT_PKG_DIR = Path(__file__).resolve().parent.parent


class ColabAuthRequiredError(RuntimeError):
    pass


class ColabManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_activity: float = 0.0
        self._active_session: Optional[str] = None
        self._idle_timer: Optional[threading.Timer] = None

    def colab_bin(self) -> Optional[str]:
        return shutil.which("colab") or (str(Path.home() / ".local/bin/colab") if (Path.home() / ".local/bin/colab").exists() else None)

    def _base_cmd(self, cfg: ColabConfig, auth_mode: Optional[str] = None) -> list[str]:
        b = self.colab_bin()
        if not b:
            raise RuntimeError("`colab` CLI not found. Install with: uv tool install google-colab-cli")
        mode = auth_mode or cfg.auth_mode
        cmd = [b, f"--auth={mode}"]
        if cfg.public_api:
            cmd.append("--public-api")
        return cmd

    def _probe_one_mode(self, cfg: ColabConfig, mode: str) -> tuple[bool, list[str], str]:
        try:
            sp = subprocess.run(
                self._base_cmd(cfg, auth_mode=mode) + ["sessions"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                timeout=12,
            )
            out = (sp.stdout or "").strip()
        except subprocess.TimeoutExpired:
            return False, [], "Colab CLI timed out waiting for authentication."
        except Exception as e:
            return False, [], str(e)

        needs_auth = any(
            tok in out.lower()
            for tok in (
                "to authorize colab-cli",
                "enter the authorization code",
                "accounts.google.com/o/oauth2",
                "401",
                "invalid_grant",
                "could not automatically determine credentials",
                "aborted.",
            )
        )
        if needs_auth or sp.returncode != 0:
            return False, [], out[:400]

        sessions = [
            ln.strip()
            for ln in out.splitlines()
            if ln.strip() and not ln.startswith("Warning:") and "no active sessions" not in ln.lower()
        ]
        return True, sessions, ""

    def _whoami_email(self, cfg: ColabConfig, mode: str) -> str:
        try:
            wp = subprocess.run(
                self._base_cmd(cfg, auth_mode=mode) + ["whoami"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                timeout=10,
            )
            for ln in (wp.stdout or "").splitlines():
                if ln.strip().lower().startswith("email:"):
                    return ln.split(":", 1)[1].strip()
        except Exception:
            pass
        return ""

    def probe_status(self, cfg: Optional[ColabConfig] = None) -> dict[str, Any]:
        cfg = cfg or load_settings().colab
        b = self.colab_bin()
        if not b:
            return {
                "installed": False,
                "version": "",
                "authenticated": False,
                "auth_mode": cfg.auth_mode,
                "sessions": [],
                "reason": "`colab` CLI is not installed.",
                "auth_commands": ["uv tool install google-colab-cli", "colab --auth=adc sessions"],
            }

        ver = ""
        try:
            vp = subprocess.run([b, "version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=6)
            ver = (vp.stdout or "").strip()
        except Exception:
            pass

        # Try configured auth mode first, then automatically fall back to the other mode
        # (on headless Linux without a desktop keyring, ADC works even when oauth2 cannot store tokens).
        modes_to_try = [cfg.auth_mode, "adc" if cfg.auth_mode == "oauth2" else "oauth2"]
        last_err = ""
        for mode in modes_to_try:
            ok, sessions, err = self._probe_one_mode(cfg, mode)
            if ok:
                email = self._whoami_email(cfg, mode)
                return {
                    "installed": True,
                    "version": ver,
                    "authenticated": True,
                    "auth_mode": mode,
                    "email": email,
                    "sessions": sessions,
                    "active_session": self._active_session or cfg.session_name,
                    "accelerator": cfg.accelerator,
                    "reason": "",
                    "auth_commands": [],
                }
            last_err = err

        return {
            "installed": True,
            "version": ver,
            "authenticated": False,
            "auth_mode": cfg.auth_mode,
            "email": "",
            "sessions": [],
            "reason": "Google Colab CLI needs one-time sign-in (prefer ADC on Linux without a desktop keyring).",
            "raw_hint": last_err,
            "auth_commands": self._auth_help_commands(cfg),
        }

    def _auth_help_commands(self, cfg: ColabConfig) -> list[str]:
        if cfg.auth_mode == "adc":
            return [
                "gcloud auth application-default login --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory",
                "colab --auth=adc sessions",
            ]
        return [
            "colab sessions   # Complete the browser OAuth code once",
            "# Or for headless ADC auth:",
            "gcloud auth application-default login --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory",
        ]

    def _touch_activity(self, cfg: ColabConfig) -> None:
        with self._lock:
            self._last_activity = time.time()
            if self._idle_timer:
                self._idle_timer.cancel()
            if cfg.session_mode == "warm" and cfg.auto_stop_idle_min > 0 and self._active_session:
                t = threading.Timer(cfg.auto_stop_idle_min * 60.0, self._maybe_auto_stop, args=(cfg, self._active_session))
                t.daemon = True
                t.start()
                self._idle_timer = t

    def _maybe_auto_stop(self, cfg: ColabConfig, session_name: str) -> None:
        with self._lock:
            idle_s = time.time() - self._last_activity
        if idle_s >= cfg.auto_stop_idle_min * 60.0 - 5:
            try:
                self.stop_session(session_name, cfg)
            except Exception:
                pass

    def start_session(self, cfg: Optional[ColabConfig] = None, progress_cb: Optional[Callable[[str, float], None]] = None) -> dict[str, Any]:
        cfg = cfg or load_settings().colab
        cmd = self._base_cmd(cfg) + ["new", "-s", cfg.session_name]
        if cfg.accelerator and cfg.accelerator != "CPU":
            cmd += ["--gpu", cfg.accelerator]
        if cfg.high_mem and cfg.accelerator in ("CPU", "T4", "A100"):
            cmd.append("--high-mem")
        if progress_cb:
            progress_cb(f"Provisioning Colab {cfg.accelerator} session '{cfg.session_name}'…", 0.1)
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=180)
        out = (proc.stdout or "").strip()
        if "to authorize colab-cli" in out.lower() or "enter the authorization code" in out.lower():
            raise ColabAuthRequiredError("Colab CLI requires sign-in before provisioning a T4 GPU session.")
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to start Colab session ({cfg.accelerator}): {out[:400]}")
        with self._lock:
            self._active_session = cfg.session_name
        self._touch_activity(cfg)
        return {"session": cfg.session_name, "accelerator": cfg.accelerator, "output": out[:400]}

    def stop_session(self, session_name: Optional[str] = None, cfg: Optional[ColabConfig] = None) -> dict[str, Any]:
        cfg = cfg or load_settings().colab
        sname = session_name or self._active_session or cfg.session_name
        cmd = self._base_cmd(cfg) + ["stop", "-s", sname]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=60)
        with self._lock:
            if self._active_session == sname:
                self._active_session = None
            if self._idle_timer:
                self._idle_timer.cancel()
                self._idle_timer = None
        return {"stopped": proc.returncode == 0, "session": sname, "output": (proc.stdout or "").strip()[:300]}

    def get_session_url(self, session_name: Optional[str] = None, cfg: Optional[ColabConfig] = None) -> str:
        cfg = cfg or load_settings().colab
        sname = session_name or cfg.session_name
        proc = subprocess.run(self._base_cmd(cfg) + ["url", "-s", sname], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, timeout=15)
        return (proc.stdout or "").strip()

    def build_worker_bundle(self, job_spec: dict[str, Any], out_zip: Path) -> Path:
        """Package pure-Python engine + models + worker script + job_spec.json into a compact zip."""
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("job_spec.json", json.dumps(job_spec, indent=2))
            for rel in ("__init__.py", "models.py"):
                p = ROOT_PKG_DIR / rel
                if p.exists():
                    zf.write(p, arcname=f"clipmint_studio/{rel}")
            eng_dir = ROOT_PKG_DIR / "engine"
            for p in eng_dir.glob("*.py"):
                zf.write(p, arcname=f"clipmint_studio/engine/{p.name}")
            worker_p = Path(__file__).parent / "worker.py"
            zf.write(worker_p, arcname="worker.py")
        return out_zip

    def _stream_exec_script(
        self,
        cmd: list[str],
        progress_cb: Optional[Callable[[str, float, dict[str, Any]], None]] = None,
        timeout: int = 3600,
    ) -> dict[str, Any]:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, bufsize=1)
        last_result: dict[str, Any] = {}
        tail: list[str] = []
        assert proc.stdout is not None
        last_error_msg = ""
        for raw_line in proc.stdout:
            line = ANSI_RE.sub("", raw_line).rstrip()
            if MARKER in line:
                payload_s = line.split(MARKER, 1)[1].strip()
                try:
                    evt = json.loads(payload_s)
                    if evt.get("type") == "result":
                        last_result = evt.get("data", {})
                    elif evt.get("type") == "error":
                        last_error_msg = str(evt.get("message", "")).splitlines()[0]
                    if progress_cb:
                        progress_cb(str(evt.get("message", "")), float(evt.get("progress", 0.0)), evt)
                    continue
                except Exception:
                    pass
            if line:
                tail.append(line)
                if len(tail) > 40:
                    tail.pop(0)
                if "to authorize colab-cli" in line.lower() or "enter the authorization code" in line.lower():
                    proc.kill()
                    raise ColabAuthRequiredError("Colab CLI requires authentication before running GPU jobs.")
                if progress_cb and not line.startswith("[colab]"):
                    progress_cb(line[:180], -1.0, {"type": "log"})
        rc = proc.wait(timeout=timeout)
        if rc != 0:
            summary = last_error_msg or " | ".join(l for l in tail[-6:] if l.strip())
            raise RuntimeError(f"Colab remote job failed (exit {rc}): {summary[:500]}")
        return last_result

    def execute_remote_job(
        self,
        job_spec: dict[str, Any],
        local_source_path: Optional[Path],
        local_out_dir: Path,
        cfg: Optional[ColabConfig] = None,
        progress_cb: Optional[Callable[[str, float, dict[str, Any]], None]] = None,
    ) -> dict[str, Any]:
        """Run a full analyze or render job on Google Colab GPU (T4 / L4 / A100) and retrieve outputs."""
        cfg = cfg or load_settings().colab
        status = self.probe_status(cfg)
        if not status["authenticated"]:
            raise ColabAuthRequiredError(status["reason"] or "Google Colab CLI is not signed in.")
        if status.get("auth_mode") and status["auth_mode"] != cfg.auth_mode:
            cfg = cfg.model_copy(update={"auth_mode": status["auth_mode"]})

        local_out_dir.mkdir(parents=True, exist_ok=True)
        work_tmp = local_out_dir / ".colab_tmp"
        work_tmp.mkdir(parents=True, exist_ok=True)
        bundle_zip = self.build_worker_bundle(job_spec, work_tmp / "bundle.zip")

        sname = cfg.session_name
        ephemeral = cfg.session_mode == "ephemeral"
        if not ephemeral:
            # Reuse existing warm session or create one
            existing = any(sname in ln for ln in status.get("sessions", []))
            if not existing:
                self.start_session(cfg, lambda m, p: progress_cb and progress_cb(m, p * 0.1, {"stage": "colab_boot"}))
            else:
                self._touch_activity(cfg)

            if progress_cb:
                progress_cb("Uploading ClipMint Studio GPU engine bundle…", 0.12, {"stage": "upload"})
            subprocess.run(
                self._base_cmd(cfg) + ["upload", "-s", sname, str(bundle_zip), "/content/clipmint_bundle.zip"],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=120,
            )

            # Upload local source video directly to /content/ (guaranteed to exist on fresh VMs)
            if local_source_path and local_source_path.exists() and not job_spec.get("source_url"):
                remote_src = f"/content/{local_source_path.name}"
                if progress_cb:
                    sz = local_source_path.stat().st_size / (1024 * 1024)
                    progress_cb(f"Uploading source media ({sz:.1f} MB) to Colab {cfg.accelerator}…", 0.18, {"stage": "upload"})
                up = subprocess.run(
                    self._base_cmd(cfg) + ["upload", "-s", sname, str(local_source_path), remote_src],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=900,
                )
                if up.returncode != 0:
                    raise RuntimeError(f"Colab upload failed: {(up.stdout or '').strip()[-400:]}")

            bootstrap_py = work_tmp / "run_remote.py"
            bootstrap_py.write_text(
                "import os, zipfile, subprocess, sys\n"
                "os.makedirs('/content/clipmint_work/code', exist_ok=True)\n"
                "with zipfile.ZipFile('/content/clipmint_bundle.zip') as zf:\n"
                "    zf.extractall('/content/clipmint_work/code')\n"
                "for _k in list(sys.modules):\n"
                "    if _k == 'worker' or _k.startswith('clipmint_studio'):\n"
                "        del sys.modules[_k]\n"
                "if '/content/clipmint_work/code' not in sys.path:\n"
                "    sys.path.insert(0, '/content/clipmint_work/code')\n"
                "import worker\n"
                "worker.run_job('/content/clipmint_work/code/job_spec.json')\n",
                encoding="utf-8",
            )
            exec_cmd = self._base_cmd(cfg) + ["exec", "-s", sname, "--timeout", "600", "-f", str(bootstrap_py)]
            result = self._stream_exec_script(exec_cmd, progress_cb=progress_cb)
            self._touch_activity(cfg)

            # Pull back output archive
            remote_out_zip = result.get("output_zip", "/content/clipmint_work/outputs.zip")
            local_out_zip = work_tmp / "outputs.zip"
            if progress_cb:
                progress_cb("Downloading rendered clips & artifacts from T4 GPU…", 0.94, {"stage": "download"})
            subprocess.run(
                self._base_cmd(cfg) + ["download", "-s", sname, remote_out_zip, str(local_out_zip)],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=600,
            )
            with zipfile.ZipFile(local_out_zip) as zf:
                zf.extractall(local_out_dir)
            result_json_p = local_out_dir / "result.json"
            if result_json_p.exists():
                return json.loads(result_json_p.read_text(encoding="utf-8"))
            return result

        # Ephemeral one-shot mode via `colab run --gpu T4`
        raise RuntimeError(
            "Ephemeral `colab run` mode cannot transfer local bundles prior to boot. "
            "Switch Session Mode to 'Warm Reusable Session' in Settings → Colab T4 GPU."
        )


COLAB = ColabManager()
