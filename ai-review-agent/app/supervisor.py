"""Start the review worker beside the API process."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

WORKER_STOP_TIMEOUT_SECONDS = 10
WORKER_WATCH_INTERVAL_SECONDS = 1.0
HUB_ROOT = Path(__file__).resolve().parents[1]


def start_worker() -> Any:
    return subprocess.Popen([sys.executable, "-m", "app.queue_worker"], cwd=str(HUB_ROOT))


def stop_worker(proc: Any) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=WORKER_STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=WORKER_STOP_TIMEOUT_SECONDS)


def watch_worker(proc: Any, stop_event: threading.Event) -> None:
    def _watch() -> None:
        while not stop_event.wait(WORKER_WATCH_INTERVAL_SECONDS):
            if proc.poll() is not None:
                os._exit(1)

    threading.Thread(target=_watch, name="hub-worker-watch", daemon=True).start()
