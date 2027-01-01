import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.price_text import is_implausible_jump, js_gbp_amount, parse_gbp

APP = Path(__file__).resolve().parents[1] / "app"

READINGS = [
    ("£240.49", 240.49),
    ("£1,299.00", 1299.0),
    ("£280.", 280.0),
    ("GBP 149", 149.0),
    ("149.99", 149.99),
    ("RTX 3060 12GB £87.99", 87.99),
    ("£240,49", 0.0),
    ("240,49", 0.0),
    ("925,91 €", 0.0),
    ("EUR 240.49", 0.0),
    ("US $99.00", 0.0),
    ("£1.299,00", 0.0),
    ("", 0.0),
    (None, 0.0),
]


@pytest.mark.parametrize("text,expected", READINGS)
def test_parse_gbp(text, expected):
    assert parse_gbp(text) == expected


# accessories and upgrade_parts cannot be imported (they need a model that no
# longer exists); the source check below covers them.
@pytest.mark.parametrize("module_name,function_name", [
    ("app.services.scraper", "_parse_price"),
    ("app.services.playwright_scraper", "_parse_price"),
    ("app.services.resale_scraper", "_parse_price"),
    ("app.services.auction_scrapers", "_parse_price"),
    ("app.swarms.cases", "_parse_price"),
])
def test_scraper_parsers_never_drop_a_decimal_comma(module_name, function_name):
    parse = getattr(__import__(module_name, fromlist=[function_name]), function_name)
    assert parse("£240,49") == 0.0
    assert parse("£1,240.49") == 1240.49


def test_marketplace_parser_joins_split_digits_and_rejects_decimal_comma():
    from app.services.scraper import _parse_marketplace_price

    assert _parse_marketplace_price("RTX3060 12G £87 . 39") == 87.39
    assert _parse_marketplace_price("RTX3060 £87,39") == 0.0


def test_no_scraper_strips_commas_before_validating():
    stripping = re.compile(r"""\.replace\(\s*(?:['"],['"]|/,/g)\s*,\s*['"]['"]\)""")
    offenders = []
    for folder in ("services", "swarms", "scrapers", "gem_radar/adapters"):
        for path in (APP / folder).glob("*.py"):
            if path.name in {"price_text.py", "email_monitor.py", "delivery_filters.py",
                             "playbook_product_capture.py", "amazon_bestsellers.py",
                             "dropreference_scraper.py"}:  # a euro source, converted later
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if stripping.search(line) and "feedback_count" not in line:
                    offenders.append(f"{path.name}:{number}")
    assert offenders == []


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_in_page_amount_matches_python_rules():
    amounts = ["240.49", "1,299.00", "280.", "240,49", "1.299,00", ""]
    script = (
        f"console.log(JSON.stringify({json.dumps(amounts)}.map(x => {js_gbp_amount('x')})))"
    )
    output = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    assert json.loads(output.stdout) == [240.49, 1299, 280, 0, 0, 0]


def test_a_hundredfold_rise_is_refused_but_a_correction_is_not():
    assert is_implausible_jump(193.49, 24049)
    assert not is_implausible_jump(24049, 193.49)
    assert not is_implausible_jump(None, 24049)


def test_fresh_capture_keeps_the_known_price_when_the_new_one_is_implausible():
    from app.services.bestseller_catalogue_sync import _apply_fresh_capture

    listing = SimpleNamespace(price=193.49, last_seen_at=None, status="active")
    row = SimpleNamespace(price=24049, captured_at=datetime(2026, 12, 25))

    assert _apply_fresh_capture(listing, row, None) is True
    assert listing.price == 193.49
