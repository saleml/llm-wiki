"""In-memory job registry for the browser UI.

Runs long-running work (plan / apply phases of `migrate_notion_raw`) in a
background thread so the browser can poll for progress via HTMX refresh.

No persistence across restarts — jobs live only for the life of the
uvicorn process. That's fine: `migrate_notion_raw` persists its own
progress to `.llm-wiki/notion_state.json`, so a restart resumes from the
last saved plan.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Job:
    id: str
    phase: str  # "planning" | "ready" | "writing" | "done" | "error"
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    progress: int = 0
    total: int | None = None
    records: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    source_root: str | None = None
    vault: str | None = None
    # Per-source overrides applied on the `apply` step. Keyed by source path.
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)


class JobRegistry:
    """Thread-safe dict of running/finished jobs plus helper methods."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()

    def create(self, *, source_root: str, vault: str) -> Job:
        with self._lock:
            job = Job(
                id=uuid.uuid4().hex[:12],
                phase="planning",
                source_root=source_root,
                vault=vault,
            )
            self._jobs[job.id] = job
            return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    def run_in_background(
        self, job: Job, target: Callable[[Job], None]
    ) -> threading.Thread:
        def _runner() -> None:
            try:
                target(job)
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    job.phase = "error"
                    job.error = f"{type(exc).__name__}: {exc}"
                    job.finished_at = time.time()

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        return thread
