"""Store Amazon's Prime flag on captured Amazon listings (dry run unless --apply).

The page capture is anonymous, so it never sees Prime. The seller API's
competitive summary lists each offer's primeDetails; a NATIONAL Prime new offer
at the captured item price marks the capture Prime-eligible. It only ever sets
True, never clears an existing flag.
"""
import argparse
import asyncio
import re

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.database import AsyncSessionLocal
from app.models.listing import Listing
from app.services.amazon_catalog_search import prime_eligibility_from_summary
from app.services.amazon_sp_api import AmazonSPAPI, AmazonSPAPIError

BATCH = 20
CAPTURE_KEY = "playbook_product_capture"


def _asin(url: str) -> str | None:
    match = re.search(r"/dp/([A-Z0-9]{10})", url or "", re.I)
    return match.group(1).upper() if match else None


async def main(apply: bool) -> None:
    api = AmazonSPAPI()
    if not api.configured:
        raise SystemExit("Amazon seller API is not configured")
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Listing).where(Listing.url.like("%amazon.co.uk%")))).scalars().all()
        targets = []
        for listing in rows:
            capture = (listing.raw_specs or {}).get(CAPTURE_KEY) or {}
            asin = _asin(listing.url)
            price = capture.get("item_gbp")
            if asin and price is not None and capture.get("prime_eligible") is not True:
                targets.append((listing, asin, float(price)))
        flagged = 0
        for start in range(0, len(targets), BATCH):
            chunk = targets[start:start + BATCH]
            asins = [asin for _, asin, _ in chunk]
            for attempt in range(8):
                try:
                    responses = (await api.get_competitive_summaries(asins)).get("responses") or []
                    break
                except AmazonSPAPIError as error:
                    if error.status_code != 429 or attempt == 7:
                        raise
                    await asyncio.sleep(60)
            for (listing, asin, price), response in zip(chunk, responses):
                if prime_eligibility_from_summary(response, price) is True:
                    flagged += 1
                    if apply:
                        specs = dict(listing.raw_specs or {})
                        specs[CAPTURE_KEY] = {**specs[CAPTURE_KEY], "prime_eligible": True,
                                              "prime_eligible_source": "sp_api_competitive_summary_national"}
                        listing.raw_specs = specs
                        flag_modified(listing, "raw_specs")
            if apply:
                await db.commit()
            print(f"{min(start + BATCH, len(targets))}/{len(targets)} checked, {flagged} Prime", flush=True)
        print(("applied" if apply else "dry run"), f"- {flagged} of {len(targets)} Amazon captures are NATIONAL Prime")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args().apply))
