"""Deterministic range-policy checks; no providers, database or services."""
from types import SimpleNamespace
from collections import Counter

from app.services.curated_catalogue_range import (
    _matches_requirement, range_bucket, select_curated_range,
)


def product(category, rank, title=None, asin=None):
    return SimpleNamespace(category=category, rank=rank,
        title=title or f"{category} product {rank}", asin=asin or f"{category}-{rank}")


def test_independent_top_twenties_including_cases():
    rows = [product(role, rank) for role in ("cpu", "motherboard", "gpu", "ram", "psu", "cooler") for rank in range(1, 26)]
    rows += [product("case", rank) for rank in range(1, 27)]
    rows += [product("storage", rank, f"1TB {interface} SSD", f"{interface}-{rank}")
        for interface in ("NVMe", "SATA") for rank in range(1, 26)]
    selected, _ = select_curated_range(rows, [])
    assert Counter(range_bucket(row.category, row.title) for row in selected) == {
        "cpu": 20, "motherboard": 20, "gpu": 20, "ram": 20, "psu": 20,
        "cooling": 20, "nvme": 20, "sata": 20, "case": 20,
    }


def test_rank_turnover_replaces_without_accumulating():
    rows = [product("psu", rank) for rank in range(1, 27)]
    first, _ = select_curated_range(rows, [])
    second, _ = select_curated_range(rows[1:], [])
    assert "psu-1" in {row.asin for row in first}
    assert "psu-20" in {row.asin for row in first}
    assert "psu-21" not in {row.asin for row in first}
    assert "psu-1" not in {row.asin for row in second}
    assert "psu-21" in {row.asin for row in second}


def test_only_needed_exception_is_added_with_reason():
    rows = [product("cpu", rank, f"AMD Ryzen 9 {9900 + rank}X Processor") for rank in range(1, 26)]
    selected, reasons = select_curated_range(rows, [{"name": "Specialist AI", "components": {"cpu": "AMD Ryzen 9 9923X"}}])
    assert len(selected) == 21
    assert reasons["cpu", "cpu-23"]["kind"] == "playbook_requirement"
    assert reasons["cpu", "cpu-23"]["cell"] == "Specialist AI"
    assert "cpu-21" not in {row.asin for row in selected}


def test_secondary_drive_requirement_has_its_own_exception():
    rows = [product("storage", rank, "2TB NVMe SSD") for rank in range(1, 26)]
    rows.append(product("storage", 23, "4TB NVMe SSD", "NVMe-4TB-23"))
    selected, reasons = select_curated_range(rows, [{"name": "Workstation", "components": {"storage": "2TB NVMe SSD + 4TB NVMe SSD"}}])
    assert len(selected) == 21
    assert reasons["storage", "NVMe-4TB-23"]["requirement"] == "4TB NVMe SSD"


def test_historical_identity_cannot_enter_normal_top_twenties():
    old = product("psu", None, "Historical PSU", "historical")
    selected, _ = select_curated_range([old], [])
    assert selected == []


def test_ambiguous_interface_and_memory_requirements():
    assert range_bucket("storage", "M.2 SSD") is None
    assert range_bucket("storage", "M.2 SATA SSD") == "sata"
    assert not _matches_requirement("ram", "128GB DDR5 UDIMM", "128GB DDR5 ECC RDIMM")


if __name__ == "__main__":
    checks = [value for name, value in list(globals().items()) if name.startswith("test_")]
    for check in checks:
        check()
    print(f"PASS: {len(checks)} isolated catalogue range policy checks")
