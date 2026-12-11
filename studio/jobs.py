"""Persistent background JobManager with live log streaming/polling (data/jobs.json)."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from studio.config import JOBS_PATH, ensure_data_dir

MAX_LOG_LINES = 300
MAX_STORED_JOBS = 50


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobContext:
    """Handle passed to background job functions for live logging and progress."""

    def __init__(self, manager: "JobManager", job_id: str) -> None:
        self._manager = manager
        self.job_id = job_id

    def log(self, message: str) -> None:
        self._manager.append_log(self.job_id, message)

    def set_progress(self, percent: int) -> None:
        self._manager.set_progress(self.job_id, percent)


class JobManager:
    """Thread-safe persistent background job runner."""

    def __init__(self, jobs_path: Optional[Path] = None, max_workers: int = 2) -> None:
        self._jobs_path = jobs_path or JOBS_PATH
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="studio-job")
        self._jobs: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        ensure_data_dir()
        if not self._jobs_path.exists():
            return
        try:
            raw = json.loads(self._jobs_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    jid = item.get("id")
                    if not jid:
                        continue
                    if item.get("status") in ("queued", "running"):
                        item["status"] = "failed"
                        item["error"] = "Interrupted by server restart."
                        item["finished_at"] = _now_iso()
                    self._jobs[jid] = item
        except Exception:
            self._jobs = {}

    def _persist(self) -> None:
        self._jobs_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(
            self._jobs.values(),
            key=lambda j: j.get("created_at", ""),
            reverse=True,
        )[:MAX_STORED_JOBS]
        self._jobs_path.write_text(json.dumps(ordered, indent=2), encoding="utf-8")

    def submit(
        self,
        job_type: str,
        title: str,
        fn: Callable[[JobContext], Any],
        episode_id: str = "",
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:10]
        record: dict[str, Any] = {
            "id": job_id,
            "job_type": job_type,
            "title": title,
            "episode_id": episode_id,
            "status": "queued",
            "progress": 0,
            "created_at": _now_iso(),
            "started_at": None,
            "finished_at": None,
            "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] Queued: {title}"],
            "result": None,
            "error": None,
        }
        with self._lock:
            self._jobs[job_id] = record
            self._persist()

        self._executor.submit(self._run_wrapper, job_id, fn)
        return dict(record)

    def _run_wrapper(self, job_id: str, fn: Callable[[JobContext], Any]) -> None:
        ctx = JobContext(self, job_id)
        with self._lock:
            job = self._jobs[job_id]
            job["status"] = "running"
            job["started_at"] = _now_iso()
            self._persist()

        try:
            result = fn(ctx)
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "completed"
                job["progress"] = 100
                job["finished_at"] = _now_iso()
                job["result"] = result
                job["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] Completed successfully.")
                self._persist()
        except Exception as exc:
            with self._lock:
                job = self._jobs[job_id]
                job["status"] = "failed"
                job["finished_at"] = _now_iso()
                job["error"] = str(exc)
                job["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] ERROR: {exc}")
                self._persist()

    def append_log(self, job_id: str, message: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["logs"].append(line)
            if len(job["logs"]) > MAX_LOG_LINES:
                job["logs"] = job["logs"][-MAX_LOG_LINES:]
            self._persist()

    def set_progress(self, job_id: str, percent: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job["progress"] = max(0, min(100, int(percent)))
            self._persist()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def list_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(
                self._jobs.values(),
                key=lambda j: j.get("created_at", ""),
                reverse=True,
            )[:limit]
            return [dict(j) for j in ordered]


_GLOBAL_JOB_MANAGER: Optional[JobManager] = None


def get_job_manager() -> JobManager:
    global _GLOBAL_JOB_MANAGER
    if _GLOBAL_JOB_MANAGER is None:
        _GLOBAL_JOB_MANAGER = JobManager()
    return _GLOBAL_JOB_MANAGER
