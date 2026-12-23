"""Keeps local .log files from growing without bound.

A log over ``max_mb`` is trimmed to its last ``keep_mb`` so recent lines stay
available. Files another process holds open for writing are skipped and
retried on the next run. The scheduler runs this hourly; the operator API can
run it now, pause it, or resume it.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger()

MB = 1024 * 1024
EXCLUDED_DIRS = {"node_modules", ".venv", ".git", "__pycache__"}
# Only the application folder and, in a source checkout, its repo-level logs
# folder. Never a filesystem root: in the container layout the app lives at /app.
APP_ROOT = Path(__file__).resolve().parents[2]
DEV_LOG_DIR = Path(tempfile.gettempdir()) / "ff-dev-logs"

_last_run: dict[str, Any] | None = None


def _roots() -> list[Path]:
    roots = [APP_ROOT]
    if APP_ROOT.name == "flipflop-api":
        roots.append(APP_ROOT.parent / "logs")
    roots.append(DEV_LOG_DIR)
    return roots


def _candidates(max_bytes: int) -> list[Path]:
    found: dict[Path, None] = {}
    for root in _roots():
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
            for name in filenames:
                if not (name.endswith(".log") or name.endswith(".log.err")):
                    continue
                path = Path(dirpath) / name
                try:
                    if path.stat().st_size > max_bytes:
                        found[path] = None
                except OSError:
                    continue
    return list(found)


def _trim(path: Path, keep_bytes: int) -> None:
    with open(path, "r+b") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - keep_bytes)
        handle.seek(start)
        tail = handle.read()
        if start > 0:
            # Begin at the first complete line so the trimmed file starts cleanly.
            newline = tail.find(b"\n")
            if newline >= 0:
                tail = tail[newline + 1:]
        handle.seek(0)
        handle.write(tail)
        handle.truncate()


def run_log_maintenance(max_mb: int = 50, keep_mb: int = 5, apply: bool = True) -> dict[str, Any]:
    """Trim oversized logs. With apply=False, only report what would change."""
    global _last_run
    started = datetime.now(timezone.utc)
    trimmed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for path in _candidates(max_mb * MB):
        size_mb = round(path.stat().st_size / MB, 1)
        entry = {"path": str(path), "size_mb": size_mb}
        if not apply:
            trimmed.append(entry)
            continue
        try:
            _trim(path, keep_mb * MB)
            trimmed.append(entry)
        except OSError as error:
            skipped.append({**entry, "reason": str(error)})
    result = {
        "applied": apply,
        "started_at": started.isoformat(),
        "max_mb": max_mb,
        "keep_mb": keep_mb,
        "files": trimmed,
        "skipped": skipped,
    }
    _last_run = result
    log.info("log_maintenance.completed", applied=apply, files=len(trimmed), skipped=len(skipped))
    return result


def last_run() -> dict[str, Any] | None:
    return _last_run


async def run_log_maintenance_job() -> dict[str, Any]:
    """Scheduler entry point. Filesystem work runs off the event loop."""
    return await asyncio.to_thread(run_log_maintenance, apply=True)
