"""Paths and one-time migration for small, file-backed runtime caches."""
from __future__ import annotations

import os
import uuid
from pathlib import Path


_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_RUNTIME_STATE_DIR = _DATA_DIR / "runtime-state"


def runtime_state_path(filename: str) -> Path:
    """Return an ignored runtime-state path, migrating its legacy file once.

    Runtime state is stored under ``data/runtime-state``. Production mounts
    ``/app/data`` from persistent host storage, and DEV keeps this directory in
    its persistent runtime worktree. The legacy tracked file is copied only
    when no runtime-state copy exists; the legacy copy is left untouched.
    """
    if Path(filename).name != filename:
        raise ValueError("Runtime-state filenames must be a single path component.")

    destination = _RUNTIME_STATE_DIR / filename
    legacy = _DATA_DIR / filename
    if destination.exists() or not legacy.is_file():
        return destination

    _RUNTIME_STATE_DIR.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{filename}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_bytes(legacy.read_bytes())
        try:
            # A same-directory hard link publishes the complete file without
            # replacing a destination another process may have created.
            os.link(temporary, destination)
        except FileExistsError:
            pass
        except OSError:
            # Fall back for filesystems that do not support hard links.
            if not destination.exists():
                temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
