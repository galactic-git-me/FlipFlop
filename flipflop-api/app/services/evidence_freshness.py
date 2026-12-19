"""Single freshness window for supplier evidence (capture runs every ~12h; tolerate missed cycles)."""
from datetime import timedelta

EVIDENCE_FRESHNESS = timedelta(hours=48)
