"""Classifies a component listing title into a reusable 3D-asset "family"
bucket — the strategy agreed 2026-08-13: model each visually-distinct
family ONCE (e.g. "ASUS ATX motherboard", "large triple-fan GPU") and reuse
that model across every catalogue variant in that bucket, instead of
generating one model per SKU or even one model per whole category.

Conservative by design: candidate listings for a slot can include complete
desktop listings alongside bare components — a scraped listing with
populated cpu/ram_gb fields matches the seeding query either way (see e.g.
"HP EliteDesk 800 G2 SFF – i5-6500 / 32GB RAM – No Storage" showing up as a
"cpu" slot candidate). A wrong bucket guess would show the customer a
materially wrong-looking part, which is worse than falling back to the
existing plain category-generic placeholder. Every classify_* function
returns None rather than a low-confidence guess — same principle as
_infer_cpu_socket etc. in compatibility_engine.py.

Where a category doesn't need bucketing at all (storage and OS — mostly
concealed / low visual variance), there's no classify_* function; callers
just get None and use the plain per-category generic.
"""
from __future__ import annotations

import re


def _norm(text: str) -> str:
    return (text or "").lower()


# ---- CPU: brand only — concealed under the cooler in practice -------------
def _classify_cpu(title: str) -> str | None:
    t = _norm(title)
    # Threadripper workstation CPUs get their own shared photo/model family.
    if re.search(r"\bthreadripper\b", t):
        return "cpu_amd_threadripper"
    if re.search(r"\bryzen\b|\bamd\b", t):
        return "cpu_amd"
    if re.search(r"\bintel\b|\bcore i[3579]\b|\bcore ultra\b", t):
        return "cpu_intel"
    return None


RAM_MANUFACTURERS = {
    "corsair": ("Corsair", r"\bcorsair\b"),
    "crucial": ("Crucial", r"\bcrucial\b"),
    "kingston": ("Kingston", r"\bkingston\b|\bhyperx\b"),
    "gskill": ("G.Skill", r"\bg[.\s-]*skill\b|\bflare[\s-]+x5\b"),
    "teamgroup": ("TeamGroup", r"\bteam[\s-]*group\b|\bt[\s-]*force\b|\bt[\s-]*create\b"),
    "v_color": ("V-Color", r"\bv[\s-]?color\b"),
    "lexar": ("Lexar", r"\blexar\b"),
    "patriot": ("Patriot", r"\bpatriot\b|\bviper\b"),
    "adata": ("ADATA", r"\badata\b|\bxpg\b"),
    "silicon_power": ("Silicon Power", r"\bsilicon[\s-]+power\b"),
    "samsung": ("Samsung", r"\bsamsung\b"),
    "micron": ("Micron", r"\bmicron\b"),
    "sk_hynix": ("SK hynix", r"\b(?:sk[\s-]*)?hynix\b"),
    "pny": ("PNY", r"\bpny\b"),
    "integral": ("Integral", r"\bintegral\b"),
    "netac": ("Netac", r"\bnetac\b"),
    "klevv": ("KLEVV", r"\bklevv\b"),
    "gigastone": ("Gigastone", r"\bgigastone\b"),
    "timetec": ("Timetec", r"\btimetec\b"),
    "owc": ("OWC", r"\bowc\b"),
    "linkmore": ("LinkMore", r"\blinkmore\b"),
    "mmoment": ("MMOMENT", r"\bmmoment\b"),
    "puskill": ("PUSKILL", r"\bpuskill\b"),
    "digiera": ("DIGIERA", r"\bdigiera\b"),
}


def _classify_ram(title: str) -> str | None:
    # Media groups by the module manufacturer, independent of DDR generation.
    # Multiple brand mentions are ambiguous; never guess from a chip supplier.
    matches = [key for key, (_, pattern) in RAM_MANUFACTURERS.items()
        if re.search(pattern, _norm(title))]
    if len(matches) == 1:
        return f"ram_{matches[0]}"
    # No brand at all: unbranded DDR kits look alike, so they share one family.
    # Several brands in one title stay unclassified (ambiguous).
    return "ram_generic" if not matches and re.search(r"\bddr[2-5]\b", _norm(title)) else None


MOTHERBOARD_MANUFACTURERS = {
    "asus": ("ASUS", r"\basus\b"),
    "msi": ("MSI", r"\bmsi\b|\bmicro[\s-]*star\b"),
    "gigabyte": ("Gigabyte", r"\bgigabyte\b|\baorus\b"),
    "asrock": ("ASRock", r"\basrock\b"),
    "biostar": ("Biostar", r"\bbiostar\b"),
    "nzxt": ("NZXT", r"\bnzxt\b"),
    "supermicro": ("Supermicro", r"\bsupermicro\b"),
    "evga": ("EVGA", r"\bevga\b"),
    "colorful": ("Colorful", r"\bcolorful\b"),
}


def _classify_motherboard(title: str) -> str | None:
    matches = [key for key, (_, pattern) in MOTHERBOARD_MANUFACTURERS.items()
        if re.search(pattern, _norm(title))]
    return f"motherboard_{matches[0]}" if len(matches) == 1 else None


def _classify_storage(title: str) -> str | None:
    t = _norm(title)
    if re.search(r"\bsata\b|2\.5(?:-inch|\s?inch|\")", t):
        return "storage_sata_2_5"
    if re.search(r"\bnvme\b|\bpci[- ]?e\b|\bpcie\b", t):
        return "storage_nvme_m2"
    return None


# ---- GPU: shape-tier, NOT brand — cooler-shroud size is what customers
# actually see; a blower reference card and a triple-fan flagship look
# nothing alike even from the same manufacturer ------------------------------
_GPU_BLOWER_HINTS = ("blower", "reference", "founders edition", "fe ")
_GPU_LARGE_HINTS = (
    "4090", "4080", "3090", "3080", "7900 xtx", "7900 xt", "6900 xt", "6950",
    "triple fan", "3-fan", "3 fan",
)
_GPU_COMPACT_HINTS = ("1650", "1660", "3050", "4060", "6400", "6500", "6600", "low profile", "sff")


def _classify_gpu(title: str) -> str | None:
    t = _norm(title)
    if re.search(r"\brtx\b|\bgtx\b|\bgeforce\b|\bnvidia\b", t):
        return "gpu_nvidia"
    if re.search(r"\bradeon\b|\brx\s?\d|\bamd\b", t):
        return "gpu_amd"
    if re.search(r"\bintel\s+arc\b|\barc\s+[ab]\d", t):
        return "gpu_intel"
    return None


# ---- Cooling: type + size — an AIO's radiator size and an LCD pump are the
# visually dominant features, not the brand -------------------------------
def _classify_cooling(title: str) -> str | None:
    t = _norm(title)
    is_aio = bool(re.search(r"\baio\b|liquid|water cool|radiator", t))
    if is_aio:
        has_lcd = "lcd" in t
        if "360" in t:
            size = "360"
        elif "420" in t:
            size = "420"
        elif "280" in t:
            size = "280"
        elif "240" in t:
            size = "240"
        elif "120" in t:
            size = "120"
        else:
            return None  # radiator size is load-bearing for AIO shape — no guess
        return f"cooling_aio_{size}_lcd" if has_lcd else f"cooling_aio_{size}"
    if re.search(r"\btower cooler\b|\bair cooler\b|\bheatsink\b|\bcpu cooler\b", t):
        return "cooling_air_tower"
    return None


# ---- Fan: size + blade style ------------------------------------------------
def _classify_fan(title: str) -> str | None:
    t = _norm(title)
    if not re.search(r"\bfan\b", t):
        return None
    size = "120" if "120" in t else ("140" if "140" in t else None)
    if not size:
        return None
    style = "rgb" if re.search(r"\brgb\b|\bargb\b", t) else "plain"
    return f"fan_{size}_{style}"


def _classify_psu(title: str) -> str | None:
    """PSUs share one standard ATX library model unless an exact asset overrides it."""
    t = _norm(title)
    if re.search(r"\bpsu\b|power supply|\d{3,4}\s?w\b|80\+|80 plus", t):
        return "psu_atx_standard"
    return None


_CLASSIFIERS = {
    "cpu": _classify_cpu,
    "ram": _classify_ram,
    "motherboard": _classify_motherboard,
    "gpu": _classify_gpu,
    "cooling": _classify_cooling,
    "fan": _classify_fan,
    "psu": _classify_psu,
    "storage": _classify_storage,
}


def classify_family(category: str, title: str) -> str | None:
    """Returns a family bucket key, or None if this category isn't bucketed
    (psu/storage/os — kept as plain per-category generics) or the title
    doesn't confidently match a known bucket."""
    classifier = _CLASSIFIERS.get(category)
    if not classifier or not title:
        return None
    return classifier(title)


# The full target bucket list this taxonomy can produce — used to drive the
# admin generation UI (one "generate" action per bucket, not per listing).
# Not exhaustive of every possible classify_family() output (brand lists can
# grow), but enough to know what to generate first.
KNOWN_FAMILY_BUCKETS: list[tuple[str, str]] = [
    ("cpu", "cpu_amd"), ("cpu", "cpu_amd_threadripper"), ("cpu", "cpu_intel"),
    *(("motherboard", f"motherboard_{brand}") for brand in MOTHERBOARD_MANUFACTURERS),
    *(("ram", f"ram_{brand}") for brand in RAM_MANUFACTURERS),
    ("ram", "ram_generic"),
    ("gpu", "gpu_nvidia"), ("gpu", "gpu_amd"), ("gpu", "gpu_intel"),
    ("cooling", "cooling_air_tower"),
    ("cooling", "cooling_aio_240"),
    ("storage", "storage_nvme_m2"), ("storage", "storage_sata_2_5"),
    ("psu", "psu_atx_standard"),
]
