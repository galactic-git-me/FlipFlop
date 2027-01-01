"""Offer every retailer's matching new products for roles the Playbook already fills.

Dry run by default. With --apply it only adds pending catalogue candidates; it
never captures, approves, prices or publishes anything.
"""
import argparse
import asyncio
import json

from app.database import AsyncSessionLocal
from app.services.playbook_requirement_catalogue import INTAKE_ROLES, link_retailer_alternatives


async def main(args):
    async with AsyncSessionLocal() as db:
        report = await link_retailer_alternatives(
            db, tuple(args.roles), per_retailer=args.per_retailer,
            per_requirement=args.per_requirement, dry_run=not args.apply)
        if args.apply:
            await db.commit()
    print(json.dumps(report, indent=2, default=str))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true', help='Write pending candidates (default is a dry run)')
    parser.add_argument('--roles', nargs='+', default=list(INTAKE_ROLES))
    parser.add_argument('--per-retailer', type=int, default=1)
    parser.add_argument('--per-requirement', type=int, default=6)
    asyncio.run(main(parser.parse_args()))
