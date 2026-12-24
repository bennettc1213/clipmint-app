"""Async job runner with Pause/Resume/Stop signals, checkpoint persistence, and SSE broadcasting."""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from .models import JobEvent, JobState


class JobController:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.pause_evt = threading.Event()
        self.pause_evt.set()  # set = running
        self.cancel_evt = threading.Event()

    def checkpoint(self) -> None:
        while not self.pause_evt.is_set():
            if self.cancel_evt.is_set():
                raise InterruptedError("Job cancelled by user.")
            time.sleep(0.25)
        if self.cancel_evt.is_set():
            raise InterruptedError("Job cancelled by user.")


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, JobState] = {}
        self._ctrls: dict[str, JobController] = {}
        self._subs: list[asyncio.Queue[JobState]] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="clipmint-job")

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[JobState]:
        q: asyncio.Queue[JobState] = asyncio.Queue(maxsize=120)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[JobState]) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def _broadcast(self, state: JobState) -> None:
        snap = state.model_copy(deep=True)
        loop = self._loop
        if not loop or loop.is_closed():
            return
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            def _put(queue=q, item=snap) -> None:
                if queue.full():
                    try:
                        queue.get_nowait()
                    except Exception:
                        pass
                try:
                    queue.put_nowait(item)
                except Exception:
                    pass
            loop.call_soon_threadsafe(_put)

    def list_jobs(self) -> list[JobState]:
        with self._lock:
            items = list(self._jobs.values())
        items.sort(key=lambda j: j.created_at, reverse=True)
        return items[:60]

    def get(self, job_id: str) -> Optional[JobState]:
        with self._lock:
            return self._jobs.get(job_id)

    def submit(
        self,
        kind: str,
        target: str,
        fn: Callable[[JobController, Callable[..., None]], dict[str, Any]],
        project_id: Optional[str] = None,
        clip_id: Optional[str] = None,
    ) -> JobState:
        state = JobState(kind=kind, project_id=project_id, clip_id=clip_id, target=target, status="queued", stage="queued", message="Queued…")
        ctrl = JobController(state.id)
        with self._lock:
            self._jobs[state.id] = state
            self._ctrls[state.id] = ctrl
        self._broadcast(state)

        def emit(message: str, progress: float = -1.0, stage: str = "", level: str = "info", data: Optional[dict[str, Any]] = None) -> None:
            ctrl.checkpoint()
            with self._lock:
                st = self._jobs[state.id]
                st.updated_at = time.time()
                if stage:
                    st.stage = stage
                if progress >= 0.0:
                    st.progress = max(0.0, min(1.0, progress))
                    elapsed = st.updated_at - st.created_at
                    if st.progress > 0.08:
                        st.eta_seconds = round(max(0.0, elapsed * (1.0 - st.progress) / st.progress), 1)
                if message:
                    st.message = message
                    st.logs.append(JobEvent(stage=st.stage, progress=st.progress, message=message, level=level, data=data or {}))  # type: ignore[arg-type]
                    if len(st.logs) > 250:
                        st.logs = st.logs[-250:]
            self._broadcast(state)

        def _worker() -> None:
            with self._lock:
                state.status = "running"
                state.stage = "running"
                state.updated_at = time.time()
            self._broadcast(state)
            try:
                res = fn(ctrl, emit)
                with self._lock:
                    state.status = "completed"
                    state.stage = "done"
                    state.progress = 1.0
                    state.eta_seconds = 0.0
                    state.result = res or {}
                    state.message = state.message or "Completed."
                    state.updated_at = time.time()
                self._broadcast(state)
            except InterruptedError:
                with self._lock:
                    state.status = "cancelled"
                    state.stage = "cancelled"
                    state.message = "Stopped by user."
                    state.updated_at = time.time()
                self._broadcast(state)
            except Exception as exc:
                err_code = None
                msg = str(exc)
                low = msg.lower()
                if "colab" in low and ("sign-in" in low or "auth" in low):
                    err_code = "COLAB_AUTH_REQUIRED"
                elif "quota" in low or "429" in low or "rate limit" in low:
                    err_code = "AI_QUOTA_EXHAUSTED"
                with self._lock:
                    state.status = "failed"
                    state.stage = "error"
                    state.error = msg
                    state.error_code = err_code
                    state.message = msg[:220]
                    state.logs.append(JobEvent(stage="error", progress=state.progress, message=msg[:400], level="err"))
                    state.updated_at = time.time()
                self._broadcast(state)

        self._pool.submit(_worker)
        return state

    def pause(self, job_id: str) -> bool:
        ctrl = self._ctrls.get(job_id)
        st = self._jobs.get(job_id)
        if not ctrl or not st or st.status != "running":
            return False
        ctrl.pause_evt.clear()
        st.status = "paused"
        st.message = "Paused."
        self._broadcast(st)
        return True

    def resume(self, job_id: str) -> bool:
        ctrl = self._ctrls.get(job_id)
        st = self._jobs.get(job_id)
        if not ctrl or not st or st.status != "paused":
            return False
        ctrl.pause_evt.set()
        st.status = "running"
        st.message = "Resumed."
        self._broadcast(st)
        return True

    def cancel(self, job_id: str) -> bool:
        ctrl = self._ctrls.get(job_id)
        st = self._jobs.get(job_id)
        if not ctrl or not st:
            return False
        ctrl.cancel_evt.set()
        ctrl.pause_evt.set()
        return True


JOBS = JobManager()
