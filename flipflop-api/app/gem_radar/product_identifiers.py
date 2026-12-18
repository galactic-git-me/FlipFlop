"""Shared marketplace identifiers used to link the same product across sources."""
from __future__ import annotations

import re
from urllib.parse import unquote


_ASIN_RE = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|exec/obidos/ASIN)/([A-Z0-9]{10})(?:[/?#]|$)",
    re.IGNORECASE,
)


def extract_asin(value: str | None) -> str | None:
    """Extract an Amazon ASIN from a product URL or a standalone listing ID."""
    if not value:
        return None
    match = _ASIN_RE.search(unquote(value))
    if match:
        return match.group(1).upper()
    # Amazon scrapes commonly use the ASIN itself as listing_id. Do not infer
    # an ASIN from arbitrary descriptive text or a larger vendor identifier.
    if re.fullmatch(r"[A-Z0-9]{10}", value.strip(), re.IGNORECASE):
        return value.strip().upper()
    return None


def categories_compatible(expected: str | None, actual: str | None) -> bool:
    if not expected or not actual:
        return True
    aliases = {
        "storage": {"storage", "ssd"},
        "ssd": {"storage", "ssd"},
        "cooler": {"cooler", "cooling"},
        "cooling": {"cooler", "cooling"},
    }
    return actual.strip().lower() in aliases.get(expected.strip().lower(), {expected.strip().lower()})


def normalise_gtin(value: str | None) -> str | None:
    """Validate GTIN-8/12/13/14 and return its internal 14-digit comparison key."""
    raw = re.sub(r'[\s-]', '', str(value or ''))
    if len(raw) not in {8, 12, 13, 14} or not raw.isascii() or not raw.isdigit() or set(raw) == {'0'}:
        return None
    check = (10 - sum(int(digit) * (3 if index % 2 == 0 else 1)
                      for index, digit in enumerate(reversed(raw[:-1]))) % 10) % 10
    return raw.zfill(14) if check == int(raw[-1]) else None


def normalise_brand(value: str | None) -> str:
    key = re.sub(r'[^a-z0-9]', '', str(value or '').casefold())
    return {'westerndigital': 'wd', 'wdblack': 'wd', 'westerndigitaltechnologiesinc': 'wd',
            'hewlettpackard': 'hp', 'kingstontechnology': 'kingston', 'kingstonfury': 'kingston',
            'corsairmemory': 'corsair', 'corsairmemoryinc': 'corsair', 'crucialtechnology': 'crucial',
            'asustek': 'asus', 'asustekcomputer': 'asus', 'asustekcomputerinc': 'asus',
            'gigabytetechnology': 'gigabyte', 'microstarinternational': 'msi',
            'microstar': 'msi', 'pnytechnologies': 'pny'}.get(key, key)


def normalise_mpn(value: str | None) -> str | None:
    """Conservative manufacturer-code normalization; suffixes and separators survive."""
    raw = re.sub(r'\s+', '', str(value or '')).upper()
    if len(raw) < 5 or len(raw) > 100 or raw in {'UNKNOWN', 'UNDEFINED', 'NONE', 'N/A', 'DOESNOTAPPLY'}:
        return None
    return raw if re.fullmatch(r'[A-Z0-9][A-Z0-9./_-]*', raw) and any(c.isdigit() for c in raw) else None


def title_part_numbers(title: str) -> set[str]:
    """Recognise manufacturer formats; arbitrary merchant SKUs are never inferred."""
    patterns = (
        r'\bSNV\d[A-Z0-9]*/[A-Z0-9]+\b',  # Kingston incl. distinct 2230/2280 variants
        r'\bMZ-[A-Z0-9]{6,}(?:/[A-Z0-9]+)?\b',
        r'\bCM[KWHDT][A-Z0-9]{8,}(?:-[A-Z0-9]+)*\b',  # Corsair memory part codes
        r'\bCT\d+[A-Z0-9]{5,}(?:-[A-Z0-9]+)*\b',
        r'\bWDS\d[A-Z0-9]{5,}(?:-[A-Z0-9]+)?\b',
        r'\bSSD\dCS\d+[A-Z0-9-]+\b',
        r'\bKF\d{3,}[A-Z0-9]+(?:[-/][A-Z0-9]+)*\b',  # Kingston Fury kits
        r'\bF[45]-[A-Z0-9]{6,}(?:-[A-Z0-9]+)+\b',  # G.Skill exact kit codes
        r'\b100-1000\d{5,}[A-Z]*\b',  # AMD boxed/tray product codes
        r'\bBX807\d+[A-Z0-9]+\b',  # Intel boxed CPUs
        r'\b(?:CP-902|CC-901)\d+[A-Z0-9-]*\b',  # Corsair PSU/case codes
        r'\bFD-C-[A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # Fractal case variants
        r'\bGV-[A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # Gigabyte graphics board SKU
        r'\bZT-[A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # Zotac graphics board SKU
        r'\b90(?:YV|MB)[A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # ASUS board/card codes
        r'\bM(?:393|378|471)[A-Z0-9]+-[A-Z0-9]+\b',  # Samsung RAM
        r'\bMTA[A-Z0-9]+-[A-Z0-9]+\b',  # Micron RAM
        r'\bHMA[A-Z0-9]+-[A-Z0-9]+\b',  # SK Hynix RAM
        r'(?<=\()\d{2}[A-Z]{2}\d{3}(?=\))',  # Explicit Lenovo part in parentheses
        r'\bCC-H[A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # NZXT case SKU, colour/revision retained
        r'\bACFRE\d{5}[A-Z0-9]*\b',  # Arctic cooler product code
        r'\bCP(?:\dK)?\d+G[A-Z0-9]+(?:-[A-Z0-9]+)*\b',  # Crucial Pro kits
        r'\bPV[VSRP]\d[A-Z0-9]+(?:-[A-Z0-9]+)*\b',  # Patriot Viper kits
        r'\bLD[45][A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # Lexar exact memory kit code
        r'\bSA400(?:S37|M8)/\d+G\b',  # Kingston SATA part, capacity retained
        r'\bP210S\d+G25\b',  # Patriot SATA SSD
        r'\b(?:DUAL|PRIME|TUF|ROG)-RTX[A-Z0-9]+(?:-[A-Z0-9]+)+\b',  # ASUS full board model code
    )
    return {code for pattern in patterns for value in re.findall(pattern, title.upper())
            if (code := normalise_mpn(value))}


def title_brand(title: str) -> str | None:
    title = re.sub(r'^\s*quick\s*view\s*', '', title, flags=re.I)
    brands = ('corsair', 'kingston', 'samsung', 'crucial', 'thermalright', 'noctua',
              'lian li', 'kolink', 'gigabyte', 'asrock', 'asus', 'msi', 'patriot',
              'lexar', 'silicon power', 'fractal design', 'be quiet', 'nzxt', 'fsp',
              'g.skill', 'zotac', 'pny', 'western digital', 'wd black', 'adata',
              'intel', 'amd', 'lenovo', 'micron', 'sk hynix', 'hp', 'hpe',
              'arctic', 'asustek computer', 'micro-star international', 'micro star', 'deepcool',
              'apnx', 'montech', 'phanteks', 'hyte', 'cit', 'hyxn', 'foifkin',
              'ansaite', 'pczzoi', 'pc cooler', 'gamemax', 'thermaltake',
              'antec', 'silverstone', 'azza', 'cooler master', 'zalman', 'cougar',
              'inwin', 'jonsbo', 'raijintek', 'sharkoon')
    matches = [(match.start(), normalise_brand(brand)) for brand in brands
               if (match := re.search(r'\b' + re.escape(brand).replace(r'\ ', r'[\s_-]+') + r'\b', title, re.I))]
    return min(matches)[1] if matches else None


def case_variant_facts(title: str, colour: str | None = None) -> dict:
    """Extract a conservative, retailer-stable PC case model and finish key.

    Case titles often omit MPNs. Keep a model alias only when a recognized
    manufacturer is followed by a specific model name; remove case type and
    marketing feature words, and retain color/RGB as separate variant facts.
    """
    value = str(title or "")
    brand = title_brand(value)
    if not brand:
        return {}
    words = list(re.finditer(r"[A-Za-z0-9]+", value))
    brand_match = None
    for start in range(len(words)):
        for end in range(start + 1, min(len(words), start + 4) + 1):
            candidate = value[words[start].start():words[end - 1].end()]
            if normalise_brand(candidate) == brand:
                brand_match = words[start].start(), words[end - 1].end()
                break
        if brand_match:
            break
    if not brand_match:
        return {}

    tail = value[brand_match[1]:]
    tail = re.split(r"[,|;\u2013\u2014]|\s+-\s+", tail, maxsplit=1)[0]
    tail = re.split(
        r"\b(?:tempered\s+glass|mid[-\s]?tower|full[-\s]?tower|mini[-\s]?tower|"
        r"micro[-\s]?atx|m[-\s]?atx|e[-\s]?atx|mini[-\s]?itx|atx|"
        r"pc\s+case|computer\s+case|gaming\s+pc\s+case|case|chassis)\b",
        tail, maxsplit=1, flags=re.I,
    )[0]
    colours = {
        "black": "black", "charcoal": "black", "white": "white", "snow": "white",
        "grey": "grey", "gray": "grey", "silver": "silver", "red": "red",
        "blue": "blue", "green": "green", "pink": "pink", "schwarz": "black",
        "weiss": "white", "weiß": "white",
    }
    explicit_colour = str(colour or "").strip().casefold()
    colour_key = colours.get(explicit_colour)
    if colour_key is None:
        for token, normalized in colours.items():
            if re.search(rf"\b{token}\b", value, re.I):
                colour_key = normalized
                break
    noise = {
        "airflow", "argb", "atx", "black", "blue", "case", "charcoal", "chassis",
        "chamber", "compact", "computer", "dual", "fans", "fan", "full", "gaming", "glass",
        "gray", "green", "grey", "high", "itx", "matx", "mesh", "mid",
        "panoramic", "panel", "pc", "pink", "pre", "performance", "rgb", "silver", "modular",
        "snow", "tempered", "tower", "white", "wood", "installed",
    }
    tokens = re.findall(r"[A-Za-z0-9]+", tail.casefold())
    model_tokens = [token for token in tokens if token not in noise]
    model = "".join(model_tokens)
    if not model or len(model) < 3 or model in {"gaming", "computer", "desktop"}:
        return {}
    return {
        "case_model": model,
        "colour": colour_key or "unknown_colour",
        "rgb": bool(re.search(r"\b(?:a?rgb)\b", value, re.I)),
        # Mesh and tempered-glass editions are different products; "unspecified"
        # keeps a title that omits the panel from being merged with either.
        "panel": ("glass" if re.search(r"\bglass\b", value, re.I)
                  else "mesh" if re.search(r"\bmesh\b", value, re.I) else "unspecified"),
    }


def canonical_cpu_model(title: str, brand: str | None = None) -> str | None:
    """Return a CPU product key based on manufacturer and exact model code.

    Retail titles often omit the Ryzen/Core tier (for example, ``Ryzen
    9800X3D`` instead of ``Ryzen 7 9800X3D``). The tier is not needed to
    distinguish the actual processor once its full model code is present.
    """
    manufacturer = normalise_brand(brand or title_brand(title))
    value = str(title or "")
    if manufacturer == "amd":
        slug = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
        if m := re.search(r"\b(?:amd\s+)?(?:ryzen(?:sets)?\s+|r\s*)(?:[3579]\s+)?(\d{4,5}\s*(?:x3d|xt|x|ge|gt|g|kf|ks|k|hx|hs|h|u|f|t)?)\b", value, re.I):
            code = re.sub(r"[^a-z0-9]", "", m[1].casefold())
            return f"amd_ryzen_{code}"
        if m := re.fullmatch(r"amd_ryzen(?:_[3579])?_(\d{4,5}[a-z0-9]*)", slug):
            return f"amd_ryzen_{m[1]}"
    elif manufacturer == "intel":
        slug = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
        if m := re.search(r"\b(?:intel\s+)?(?:core\s+)?i[3579][- ]?(\d{4,5}[a-z]{0,3})\b|\b(?:intel\s+)?core\s+(\d{4,5}[a-z]{0,3})\b", value, re.I):
            code = re.sub(r"[^a-z0-9]", "", (m[1] or m[2]).casefold())
            return f"intel_core_{code}"
        if m := re.fullmatch(r"intel_core(?:_i[3579])?_(\d{4,5}[a-z0-9]*)", slug):
            return f"intel_core_{m[1]}"
    return None


def variant_facts(title: str, category: str | None, *, colour: str | None = None) -> dict:
    """Only explicit identity fields. Unknown fields remain absent."""
    value = title.casefold()
    category = {'storage': 'ssd', 'storage_secondary': 'ssd', 'cooling': 'cooler'}.get(category, category)
    facts = {}
    if category in {'ram', 'ssd'}:
        kit = re.search(r'\b(\d+)\s*[x×]\s*(\d+)\s*gb\b', value)
        capacity = re.search(r'\b(\d+(?:\.\d+)?)\s*(tb|gb)\b', value)
        if category == 'ram' and kit:
            facts.update(capacity_gb=int(kit[1])*int(kit[2]), modules=int(kit[1]), module_gb=int(kit[2]))
        elif capacity:
            facts['capacity_gb'] = int(float(capacity[1])*(1000 if capacity[2]=='tb' else 1))
    if category == 'ram':
        for key, pattern in [('ddr',r'\bddr\s*([345])\b'), ('speed',r'\b(\d{4,5})\s*(?:mhz|mt/s)\b'),
                             ('cl',r'\b(?:cl|c)\s*(\d{2})\b')]:
            if match := re.search(pattern,value): facts[key] = int(match[1])
        if 'speed' not in facts:
            # Retail titles commonly abbreviate the data rate as "DDR5-6000"
            # or "DDR4 3200" without writing MHz/MT/s. Anchor the fallback to
            # the generation token so capacities and unrelated numbers cannot
            # be mistaken for memory speed.
            if match := re.search(r'\bddr[345][\s-]+(\d{3,5})\b', value):
                facts['speed'] = int(match[1])
        for family in (r'vengeance\s*rgb\s*pro\s*sl',r'vengeance\s*rgb\s*pro',r'vengeance\s*rgb\s*rs',r'vengeance\s*lpx',
                       r'vengeance\s*rgb',r'vengeance',r'dominator\s*titanium',r'fury\s*beast',r'viper\s*venom'):
            if match := re.search(family,value):
                facts['family']=re.sub(r'\s+','',match[0]); break
    if category == 'ssd':
        if match := re.search(r'\b(2230|2242|2260|2280|22110)\b',value): facts['form_factor']=match[1]
    if category == 'case':
        facts.update(case_variant_facts(title, colour))
    return facts


def identity_conflicts(title: str, data: dict | None, category: str | None = None) -> list[str]:
    """Reject cached metadata which contradicts explicit current source facts."""
    data = data or {}
    conflicts = []
    if data.get('identity_status') == 'conflict': return ['quarantined']
    if not categories_compatible(category, data.get('category')): conflicts.append('category')
    actual_brand = title_brand(title)
    if actual_brand and data.get('brand') and actual_brand != normalise_brand(data['brand']): conflicts.append('brand')
    actual = variant_facts(title, category or data.get('category'))
    specs = data.get('specs') or {}
    identity_title = (data.get('identity_source_title') or data.get('source_title')
                      or str(data.get('model') or '').replace('-', ' '))
    expected = variant_facts(str(identity_title), category or data.get('category'))
    expected.update(data.get('variant_facts') or {})
    if (category or data.get('category')) == 'cpu':
        from app.services.benchmark_normaliser import normalise_cpu
        clean = lambda text: re.sub(r'\bryzensets\b','Ryzen',text,flags=re.I)
        known = r'ryzen|core|xeon|epyc|threadripper|pentium|celeron|athlon'
        model = str(data.get('model') or '').replace('-',' ')
        claims = data.get('identity_claims') or []
        model_is_part_number = any(
            claim.get('kind') in {'mpn', 'model_number'}
            and str(claim.get('value') or '').casefold() == str(data.get('model') or '').casefold()
            for claim in claims
        )
        comparison_model = data.get('identity_source_title') if model_is_part_number else model
        actual_cpu = canonical_cpu_model(clean(title), actual_brand or data.get('brand'))
        expected_cpu = canonical_cpu_model(clean(str(comparison_model or '')), data.get('brand'))
        left, right = normalise_cpu(clean(title)), normalise_cpu(clean(str(comparison_model or '')))
        if actual_cpu and expected_cpu:
            if actual_cpu != expected_cpu:
                conflicts.append('cpu_model')
        elif left and re.search(known, left) and (not right or not re.search(known, right) or left != right):
            conflicts.append('cpu_model')
    for target, aliases in {'capacity_gb':('capacity_gb',),'modules':('modules','module_count','sticks'),
                            'speed':('speed_mhz',),'cl':('cl','cas_latency')}.items():
        for alias in aliases:
            if specs.get(alias) is not None:
                try: expected[target] = int(specs[alias])
                except (ValueError, TypeError): pass
                break
    if str(specs.get('type') or '').lower() in {'ddr3','ddr4','ddr5'}: expected['ddr']=int(specs['type'][-1])
    if (category or data.get('category')) == 'case':
        actual_case_model = actual.get('case_model')
        expected_case_model = expected.get('case_model')
        if actual_case_model and expected_case_model and actual_case_model != expected_case_model:
            conflicts.append('case_model')
        actual_colour = actual.get('colour')
        expected_colour = expected.get('colour')
        if (actual_colour and actual_colour != 'unknown_colour' and expected_colour
                and expected_colour != 'unknown_colour' and actual_colour != expected_colour):
            conflicts.append('colour')
        actual_panel = actual.get('panel')
        expected_panel = expected.get('panel')
        if (actual_panel in {'glass', 'mesh'} and expected_panel in {'glass', 'mesh'}
                and actual_panel != expected_panel):
            conflicts.append('panel')
    is_case = (category or data.get('category')) == 'case'
    for key in actual.keys() & expected.keys():
        # Case model/colour/panel were compared above with unknown values excluded.
        if is_case and key in {'case_model', 'colour', 'panel'}: continue
        if key == 'family' and title_part_numbers(title) & title_part_numbers(str(data.get('model') or '')):
            continue  # A shortened marketing family is not a different exact MPN.
        # Old SSD metadata uses both decimal GB and binary GiB for a marketed TB.
        if key=='capacity_gb' and (category or data.get('category')) in {'ssd','storage','storage_secondary'}:
            a,b=actual[key],expected[key]
            if a%1000==0 and b==a//1000*1024: continue
        if actual[key] != expected[key]: conflicts.append(key)
    return sorted(set(conflicts))


def identity_has_variant_evidence(title: str, data: dict) -> bool:
    """A family-only alias cannot establish an exact RAM kit or SSD variant."""
    category = data.get('category')
    if category not in {'ram', 'ssd', 'storage', 'storage_secondary'}:
        return True
    title_codes = title_part_numbers(title)
    model_codes = title_part_numbers(str(data.get('model') or ''))
    model_codes.update(claim.get('value') for claim in data.get('identity_claims', [])
                       if claim.get('kind') == 'mpn' and claim.get('value'))
    if title_codes and model_codes and title_codes == model_codes:
        return True
    actual = variant_facts(title, category)
    expected = variant_facts(str(data.get('model') or '').replace('-', ' '), category)
    expected.update(data.get('variant_facts') or {})
    specs = data.get('specs') or {}
    for key, field in {'capacity_gb':'capacity_gb', 'modules':'module_count',
                       'speed':'speed_mhz', 'cl':'cas_latency'}.items():
        if specs.get(field) is not None:
            expected[key] = specs[field]
    if str(specs.get('type') or '').casefold() in {'ddr3','ddr4','ddr5'}:
        expected['ddr'] = int(str(specs['type'])[-1])
    return bool(actual) and all(key in expected for key in actual)
