from app.services.playbook_planning_checks import assess, case_conflicts


def test_case_conflicts_include_board_and_psu_fit_but_gpu_length_is_advisory():
    parts = {
        "motherboard": {"engineering": {"form_factor": "atx"}},
        "gpu": {"engineering": {"length_mm": 400}},
        "psu": {"engineering": {"form_factor": "sfx", "length_mm": 210}},
        "cooling": {},
    }
    case = {"engineering": {"supported_form_factors": ["micro_atx", "mini_itx"],
        "max_gpu_length_mm": 365, "psu_form_factors": ["atx"], "max_psu_length_mm": 150}}
    conflicts = case_conflicts(parts, case)
    assert any("Motherboard form factor" in item for item in conflicts)
    assert any("PSU format" in item for item in conflicts)
    assert any("PSU length" in item for item in conflicts)
    assert any("GPU length" in item for item in conflicts)


def test_missing_case_fit_facts_are_notes_not_errors():
    definition = {"components": {"ram": "32GB", "gpu": "GPU", "psu": "650W"}}
    offer = {"components": [
        {"role": "cpu", "title": "Ryzen AM4", "engineering": {"socket": "am4", "integrated_graphics": True}},
        {"role": "motherboard", "title": "Board", "engineering": {"socket": "am4", "form_factor": "atx"}},
        {"role": "ram", "title": "32GB DDR4", "engineering": {"ram_type": "ddr4", "ram_modules": 2}},
        {"role": "gpu", "title": "GPU 8GB", "engineering": {"length_mm": 300}},
        {"role": "psu", "title": "650W ATX PSU", "engineering": {"form_factor": "atx", "length_mm": 150}},
        {"role": "case", "title": "Case", "engineering": {}},
    ]}
    result = assess(definition, offer)
    assert not any(error.startswith("Case fit") for error in result["errors"])
    offer["components"][-1]["engineering"] = {"supported_form_factors": ["micro_atx"],
        "psu_form_factors": ["atx"], "max_psu_length_mm": 140}
    errors = assess(definition, offer)["errors"]
    assert any("Motherboard form factor is not supported" in error for error in errors)
    assert any("PSU length 150 exceeds" in error for error in errors)


def test_pop_mini_air_manufacturer_facts_reject_an_atx_board():
    from app.services.playbook_component_facts import manufacturer_facts
    case = {"planning_engineering": manufacturer_facts(
        "case", "Fractal Design Pop Mini Air RGB Clear Tempered Glass")}
    board = {"engineering": {"form_factor": "atx"}}
    conflicts = case_conflicts({"motherboard": board}, case)
    assert "Motherboard form factor is not supported by the chassis" in conflicts
    board["engineering"]["form_factor"] = "matx"
    assert "Motherboard form factor is not supported by the chassis" not in case_conflicts(
        {"motherboard": board}, case)
