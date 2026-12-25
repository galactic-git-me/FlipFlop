"""Reading sterling amounts from scraped text.

Prices feed GBP catalogue costs, so a wrong read is worse than no read. Only UK
notation is accepted: a comma groups thousands and a point marks pence. Stripping
every comma once turned "240,49" into 24049.
"""
import re

_UK_AMOUNT = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?")
_TOKEN = r"(\d(?:[\d.,]*\d)?)"
_STERLING = re.compile(r"(?:[£￡]|\bGBP\b)\s*" + _TOKEN, re.I)
_FOREIGN = re.compile(r"[€$¥₹]|\b(?:EUR|USD|PLN|SEK|CHF)\b", re.I)
_NUMBER = re.compile(_TOKEN)

#: A reading this many times above the price already held is a misread.
MAX_PRICE_JUMP = 10


def parse_gbp(text: object) -> float:
    """Return the sterling amount in ``text``, or 0.0 when it cannot be trusted.

    An amount marked as sterling wins. Without one, text naming another currency
    is rejected and otherwise the first number is read.
    """
    if text is None:
        return 0.0
    value = str(text).replace("\xa0", " ")
    match = _STERLING.search(value)
    if match is None:
        if _FOREIGN.search(value):
            return 0.0
        match = _NUMBER.search(value)
    if match is None or not _UK_AMOUNT.fullmatch(match.group(1)):
        return 0.0
    return float(match.group(1).replace(",", ""))


def is_implausible_jump(previous: object, new: object) -> bool:
    """True when ``new`` is so far above ``previous`` that it must be a misread.

    Only rises are refused, so a corrected price can always replace a bad one.
    """
    if not previous or not new or float(previous) <= 0:
        return False
    return float(new) >= float(previous) * MAX_PRICE_JUMP


def js_gbp_amount(expression: str) -> str:
    """JavaScript that applies the same number rules to a captured amount.

    Written without backslashes or braces beyond the quantifiers so it can be
    placed in any of the in-page extraction scripts.
    """
    return (
        "((t)=>/^([0-9]{1,3}(,[0-9]{3})+|[0-9]+)([.][0-9]{1,2})?$/.test(t)"
        "?Number(t.split(',').join('')):0)"
        f"(String({expression}||'').replace(/[.,]+$/,''))"
    )
