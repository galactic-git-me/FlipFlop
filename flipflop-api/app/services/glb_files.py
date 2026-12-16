"""Whether a model counts as present: its .glb file exists where the app serves it."""
from pathlib import Path
from urllib.parse import urlparse

MEDIA_ROOT = Path(__file__).resolve().parents[2] / "data" / "3d-media"


def glb_file_available(glb_ref: str | None, media_root: Path = MEDIA_ROOT) -> bool:
    """True when ``glb_ref`` points at a served .glb file that exists.

    Locally served refs (/api/3d-media/<name>) must exist on disk. Remote
    http(s) refs are trusted as available. A database row alone is not a model.
    """
    if not glb_ref:
        return False
    parsed = urlparse(glb_ref)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.path.startswith("/api/3d-media/"):
        name = Path(parsed.path).name
        return bool(name) and name.lower().endswith(".glb") and (media_root / name).is_file()
    return True
