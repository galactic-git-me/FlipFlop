"""Deterministic range-policy checks; no providers, database or services."""
from types import SimpleNamespace
from collections import Counter

from app.services.curated_catalogue_range import (
    _matches_requirement, range_bucket, select_curated_range,
)


def product(category, rank, title=None, asin=None):
    return SimpleNamespace(category=category, rank=rank,
        title=title or f"{category} product {rank}", asin=asin or f"{category}-{rank}")


def test_all_eligible_ranked_products_are_included_per_category():
    rows = [product(role, rank, "Desktop DDR4 DIMM 16GB RAM" if role == "ram" else None)
        for role in ("cpu", "motherboard", "gpu", "ram", "psu", "cooler") for rank in range(1, 26)]
    rows += [product("case", rank) for rank in range(1, 27)]
    rows += [product("storage", rank, f"1TB {interface} SSD", f"{interface}-{rank}")
        for interface in ("NVMe", "SATA") for rank in range(1, 26)]
    selected, _ = select_curated_range(rows, [])
    assert Counter(range_bucket(row.category, row.title) for row in selected) == {
        "cpu": 25, "motherboard": 25, "gpu": 25, "ram": 25, "psu": 25,
        "cooling": 25, "nvme": 25, "sata": 25, "case": 26,
    }


def test_rank_turnover_reconciles_all_current_products_without_accumulating():
    rows = [product("psu", rank) for rank in range(1, 27)]
    first, _ = select_curated_range(rows, [])
    second, _ = select_curated_range(rows[1:], [])
    assert "psu-1" in {row.asin for row in first}
    assert "psu-20" in {row.asin for row in first}
    assert "psu-21" in {row.asin for row in first}
    assert "psu-1" not in {row.asin for row in second}
    assert "psu-21" in {row.asin for row in second}


def test_only_needed_exception_is_added_with_reason():
    rows = [product("cpu", rank, f"AMD Ryzen 9 {9900 + rank}X Processor") for rank in range(1, 23)]
    rows.append(product("cpu", None, "AMD Ryzen 9 9923X Processor", "cpu-historical-9923"))
    selected, reasons = select_curated_range(rows, [{"name": "Specialist AI", "components": {"cpu": "AMD Ryzen 9 9923X"}}])
    assert len(selected) == 23
    assert reasons["cpu", "cpu-historical-9923"]["kind"] == "playbook_requirement"
    assert reasons["cpu", "cpu-historical-9923"]["cell"] == "Specialist AI"
    assert "cpu-21" in {row.asin for row in selected}


def test_secondary_drive_requirement_has_its_own_exception():
    rows = [product("storage", rank, "2TB NVMe SSD") for rank in range(1, 26)]
    rows.append(product("storage", None, "4TB NVMe SSD", "NVMe-4TB-historical"))
    selected, reasons = select_curated_range(rows, [{"name": "Workstation", "components": {"storage": "2TB NVMe SSD + 4TB NVMe SSD"}}])
    assert len(selected) == 26
    assert reasons["storage", "NVMe-4TB-historical"]["requirement"] == "4TB NVMe SSD"


def test_historical_identity_cannot_enter_normal_current_ranked_range():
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
