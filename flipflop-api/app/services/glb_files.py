"""Whether a model counts as present: its .glb file exists where the app serves it."""
from pathlib import Path
from urllib.parse import urlparse

MEDIA_ROOT = Path(__file__).resolve().parents[2] / "data" / "3d-media"
UPLOADS_ROOT = Path(__file__).resolve().parents[2] / "data" / "uploads"


def glb_file_available(glb_ref: str | None, media_root: Path = MEDIA_ROOT) -> bool:
    """True when ``glb_ref`` points at a served .glb file that exists.

    Locally served refs (/api/3d-media/<name>) must exist on disk. Remote
    http(s) refs are trusted as available. A database row alone is not a model.
    """
    if not glb_ref:
        return False
    parsed = urlparse(glb_ref)
    is_remote = parsed.scheme in {"http", "https"}
    if not is_remote and not (parsed.scheme == "" and parsed.path.startswith("/")):
        return False
    path = parsed.path
    if path.startswith("/api/3d-media/"):
        name = Path(path).name
        return bool(name) and name.lower().endswith(".glb") and (media_root / name).is_file()
    if path.startswith("/api/uploads/"):
        # Served from data/uploads (e.g. /api/uploads/3d-assets/<category>/<file>.glb).
        root = UPLOADS_ROOT.resolve()
        target = (root / path[len("/api/uploads/"):]).resolve()
        return root in target.parents and target.suffix.lower() == ".glb" and target.is_file()
    # Other relative paths are not served locally; remote http(s) refs are trusted.
    return is_remote
