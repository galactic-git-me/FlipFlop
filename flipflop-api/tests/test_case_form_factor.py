import pytest

from app.services.case_form_factor import infer_case_form_factor


@pytest.mark.parametrize('title,expected', [
    ('Lian Li V100 ATX Mid Tower Gaming PC Case, Mesh Front Panel', 'atx'),
    ('MSI MAG FORGE 112R Mid-Tower PC Case - Tempered Glass, ATX, Micro-ATX', 'atx'),
    ('Lian Li A3 mATX Gaming PC Case, Wood Front Panel', 'matx'),
    ('Fractal Design Core 1100 Micro ATX PC Case', 'matx'),
    ('Cooler Master NR200P Mini-ITX Case', 'itx'),
    ('Thermaltake Mini ITX Cube Case', 'itx'),
])
def test_names_the_largest_motherboard_the_case_states(title, expected):
    assert infer_case_form_factor(title) == expected


@pytest.mark.parametrize('title', [
    'Generic Mid Tower Gaming PC Case with RGB Fans',
    'Corsair 4000D Airflow Tempered Glass Case',
    '',
    None,
])
def test_returns_none_when_title_does_not_state_a_form_factor(title):
    assert infer_case_form_factor(title) is None


@pytest.mark.parametrize('title', [
    'Mini-ITX Case with 500W ATX Power Supply Included',
    'Micro-ATX Case, Supports ATX PSU, 2 Fans',
    'Compact Case with SFX or ATX PSU support',
])
def test_power_supply_standard_is_not_a_board_form_factor(title):
    result = infer_case_form_factor(title)
    assert result != 'atx'


@pytest.mark.parametrize('title', [
    'Lian Li ATX PC Case 4 Slots Vertical GPU Kit (VG4v4) - Gen 5 Riser Cable',
    'Lian Li A3 mATX Tempered Glass Panel | Glass panel accessory for A3 mATX PC case',
    'ATX Case Magnetic Dust Filter 240mm Mesh Frame',
    'Replacement Side Panel for ATX Mid Tower Case',
])
def test_case_accessories_are_not_cases(title):
    assert infer_case_form_factor(title) is None


@pytest.mark.parametrize('title', [
    'Phanteks Enthoo Pro 2 E-ATX Full Tower Case',
    'Corsair 9000D SSI-EEB Super Tower',
    'Server Rack Case EATX',
])
def test_extended_boards_are_left_for_manual_review(title):
    assert infer_case_form_factor(title) is None
