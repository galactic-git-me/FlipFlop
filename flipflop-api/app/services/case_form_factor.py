"""Conservative case form-factor inference from a retailer title.

Playbook case fit reads ``CaseCatalogue.form_factor``. Automatically linked
bestseller cases start as ``unknown`` and so can never fit any board. A retailer
title that names a motherboard standard is a usable first fact, but guessing
is worse than leaving the gap, so anything unclear returns ``None``.
"""
import re

from sqlalchemy import select

from app.models.catalogue import CaseCatalogue

UNKNOWN = 'unknown'

# ATX is also a power-supply standard; remove those mentions first.
_PSU_MENTION = re.compile(
    r'\b(?:atx|sfx(?:-l)?|tfx|flex)\s*(?:3\.\d\s*)?(?:12v\s*)?(?:psus?|power\s+suppl(?:y|ies))\b'
    r'|\b(?:psus?|power\s+suppl(?:y|ies))\s*(?:\(?\s*)?(?:atx|sfx)\b'
    r'|\batx\s*12v(?:o)?\b|\bsfx\s+or\s+atx\b|\batx\s+or\s+sfx\b',
    re.I)
_EXTENDED = re.compile(r'\b(?:e-?atx|eatx|ssi-?eeb|eeb|xl-?atx)\b', re.I)
_MINI_ITX = re.compile(r'\b(?:mini[ -]?itx|itx)\b', re.I)
_MICRO_ATX = re.compile(r'\b(?:micro[ -]?atx|matx|m-atx|μatx|uatx)\b', re.I)
_ATX = re.compile(r'\batx\b', re.I)
_ACCESSORY = re.compile(
    r'\b(?:riser|vertical\s+gpu|gpu\s+kit|accessor(?:y|ies)|dust\s+filters?|filter\s+(?:cover|mesh|frame)'
    r'|replacement|front\s+panel\s+only|bracket|cable\s+kit)\b', re.I)


def infer_case_form_factor(title: str | None) -> str | None:
    """Return 'atx', 'matx' or 'itx' when the title states it, else None.

    A case that lists several boards is named by the largest one it supports.
    Extended standards (E-ATX, SSI-EEB) are never inferred.
    """
    text = (title or '').strip()
    if not text:
        return None
    if _EXTENDED.search(text) or _ACCESSORY.search(text):
        return None
    text = _PSU_MENTION.sub(' ', text)
    if _ATX.search(_MICRO_ATX.sub(' ', text)):
        return 'atx'
    if _MICRO_ATX.search(text):
        return 'matx'
    if _MINI_ITX.search(text):
        return 'itx'
    return None


async def backfill_unknown_case_form_factors(db) -> int:
    """Fill ``unknown`` catalogue cases from their own names.

    Only ``unknown`` rows are touched, so a form factor set by a person or a
    reviewed source is never overwritten. Returns the number of rows changed.
    """
    rows = (await db.execute(
        select(CaseCatalogue).where(CaseCatalogue.form_factor == UNKNOWN))).scalars().all()
    changed = 0
    for case in rows:
        inferred = infer_case_form_factor(case.name)
        if inferred:
            case.form_factor = inferred
            changed += 1
    return changed
