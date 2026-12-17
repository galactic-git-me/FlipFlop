"""Product-page evidence captured by the Extension in the operator's own browser.

The Extension loads a retailer product page and posts the rendered HTML. The
server never fetches the page itself, so there is no outbound request to
validate: the HTML goes through the same parsers as a backend capture and is
stored by the same persistence path, labelled ``extension_browser``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import select

from app.services.playbook_product_capture import (
    PARSER_VERSION, parse_product_capture, persist_product_source_capture,
    playbook_capture_listing_ids, product_capture_refresh_due, resolve_alternate_listing_ids,
    supported_product_url)

MAX_HTML_BYTES = 3_000_000
DEFAULT_TARGET_LIMIT = 60
MAX_TARGET_LIMIT = 250
CAPTURE_METHOD = 'extension_browser'


class CaptureRejected(ValueError):
    """The submitted capture cannot be attributed to the stored listing."""


def validate_submission(listing, url: str, html: str) -> None:
    """Reject anything that is not the exact stored product page."""
    if listing is None or listing.status != 'active':
        raise CaptureRejected('Listing is not active')
    if not supported_product_url(url):
        raise CaptureRejected('Only known HTTPS retailer product URLs are supported')
    if url != listing.url:
        raise CaptureRejected('Submitted URL is not the stored listing URL')
    if not html or len(html.encode('utf-8', 'ignore')) > MAX_HTML_BYTES:
        raise CaptureRejected('Page HTML is missing or larger than the allowed size')


def parse_submission(url: str, html: str, *, now: datetime | None = None) -> dict:
    """Run the shared parsers and label the attempt as an Extension capture."""
    now = now or datetime.now(timezone.utc)
    attempt = parse_product_capture(html, url)
    return {**attempt, 'attempted_at': now.isoformat(), 'parser_version': PARSER_VERSION,
            'capture_method': CAPTURE_METHOD}


async def store_submission(db, listing, url: str, html: str, *, role=None) -> dict:
    """Validate, parse and persist one Extension capture; never publishes anything."""
    validate_submission(listing, url, html)
    attempt = parse_submission(url, html)
    outcome = await persist_product_source_capture(db, listing, 'playbook_product_capture', attempt, role=role)
    return {'outcome': outcome, 'status': attempt.get('status'), 'reason': attempt.get('reason'),
            'condition': attempt.get('condition'), 'stockStatus': attempt.get('stock_status'),
            'itemGbp': attempt.get('item_gbp')}


async def capture_targets(db, limit: int = DEFAULT_TARGET_LIMIT, *, force: bool = False) -> list[dict]:
    """Listings the Playbook relies on, oldest capture first.

    Covers each pending proposal's pinned parts and their alternate retailers'
    new offers, so every retailer is a candidate and none is preferred.
    """
    from app.models.listing import Listing
    from app.models.playbook import PlaybookProposal
    limit = max(1, min(int(limit), MAX_TARGET_LIMIT))
    proposals = (await db.execute(select(PlaybookProposal).where(
        PlaybookProposal.status == 'pending'))).scalars().all()
    ids = playbook_capture_listing_ids(proposals) | await resolve_alternate_listing_ids(db, proposals)
    if not ids:
        return []
    rows = (await db.execute(select(Listing).where(
        Listing.id.in_(ids), Listing.status == 'active'))).scalars().all()
    now = datetime.now(timezone.utc)
    due = []
    for listing in rows:
        if not supported_product_url(listing.url):
            continue
        previous = (listing.raw_specs or {}).get('playbook_product_capture') or {}
        if not force and not product_capture_refresh_due(previous, now):
            continue
        stamp = str(previous.get('observed_at') or previous.get('attempted_at') or '')
        due.append((stamp, listing))
    due.sort(key=lambda pair: (pair[0], pair[1].id))
    return [{'listingId': listing.id, 'url': listing.url,
             'host': (urlsplit(listing.url).hostname or '').lower(), 'lastCapturedAt': stamp or None}
            for stamp, listing in due[:limit]]
