"""One asset root for product discovery and the public static-file mount."""
import os
from pathlib import Path


def build_assets_root() -> Path:
    configured = os.environ.get('BUILD_ASSETS_DIR')
    if configured:
        root = Path(configured).resolve()
        if not root.is_dir():
            raise RuntimeError('Configured BUILD_ASSETS_DIR does not exist')
        return root
    repo = Path(__file__).resolve().parents[3]
    return next((path for path in (Path('/builds'), repo / 'builds') if path.is_dir()), repo / 'builds')
