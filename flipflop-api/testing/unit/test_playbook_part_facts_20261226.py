from app.services.playbook_component_facts import manufacturer_facts, resolve_primary_engineering


def resolved(role, title, **engineering):
    return resolve_primary_engineering({'role': role, 'title': title, 'engineering': engineering})


def test_h610m_manufacturer_record_overrides_retailer_form_factor():
    facts = resolved('motherboard', 'ASUS PRIME H610M-A WIFI D4', form_factor='atx', ram_slots=16)
    assert (facts['socket'], facts['form_factor'], facts['ram_slots']) == ('lga1700', 'matx', 2)
    assert facts['wifi'] and facts['bluetooth']


def test_i3_14100_has_graphics_but_14100f_is_not_matched():
    assert resolved('cpu', 'Intel Core i3-14100 Processor')['integrated_graphics'] is True
    assert manufacturer_facts('cpu', 'Intel Core i3-14100F Processor') == {}


def test_new_board_card_and_case_facts():
    assert resolved('motherboard', 'Gigabyte X870E AORUS ELITE WIFI7')['form_factor'] == 'atx'
    assert manufacturer_facts('motherboard', 'Gigabyte X870E AORUS ELITE WIFI7 ICE') == {}
    assert resolved('gpu', 'ASRock Intel Arc B570 Challenger 10GB OC')['length_mm'] == 249
    case = resolved('case', 'MSI MAG FORGE 320R AIRFLOW')
    assert case['supported_form_factors'] == ['atx', 'matx', 'itx']
