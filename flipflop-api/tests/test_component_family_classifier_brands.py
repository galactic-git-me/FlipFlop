import pytest

from app.services.component_family_classifier import classify_family


@pytest.mark.parametrize("title,family", [
    ("Viper Venom DDR5 RGB 16GB (1x16) 6000MHz CL30", "ram_patriot"),
    ("Patriot Viper Steel DDR4 16GB", "ram_patriot"),
    ("KLEVV CRAS V DDR5 RGB 32GB (2x 16GB) 6000MHz CL28", "ram_klevv"),
    ("Timetec 16GB DDR4 2400MHz UDIMM", "ram_timetec"),
    ("GIGASTONE Game TURBO 32GB Kit DDR4 3200MHz", "ram_gigastone"),
    ("OWC 128GB (4x32GB) DDR5 4800 PC5-38400", "ram_owc"),
    ("LinkMore 32GB Kit (2x16GB) DDR4 3200MHz", "ram_linkmore"),
    ("MMOMENT MD-4U 16GB DDR4 3200MHz UDIMM", "ram_mmoment"),
    ("PUSKILL DDR4 RAM 32GB (2x16GB) 3200MHz CL16", "ram_puskill"),
    ("8GB DDR4 2666MHz DIGIERA DU260 UDIMM Desktop RAM", "ram_digiera"),
])
def test_ram_brands_added_for_curated_listings_are_classified(title, family):
    assert classify_family("ram", title) == family


def test_ram_with_two_brands_stays_unclassified():
    assert classify_family("ram", "Corsair Vengeance for KLEVV boards 32GB") is None


def test_420mm_aio_gets_its_own_radiator_family():
    title = "ARCTIC Liquid Freezer III Pro 420 - AIO CPU Cooler, 3 x 140 mm Water Cooling"
    assert classify_family("cooling", title) == "cooling_aio_420"


def test_brand_only_titles_are_not_guessed():
    assert classify_family("cooling", "Thermalright") is None
    assert classify_family("gpu", "Gigabyte") is None


def test_unbranded_ddr_kits_share_a_generic_family_but_ambiguous_titles_do_not():
    from app.services.component_family_classifier import classify_family
    assert classify_family("ram", "DDR4 RAM 32GB Kit (2x16GB) 2666MHz CL19 U-DIMM") == "ram_generic"
    assert classify_family("ram", "Corsair Vengeance DDR5 32GB") == "ram_corsair"
    assert classify_family("ram", "Corsair or Kingston DDR4 16GB") is None
    assert classify_family("ram", "Desktop memory upgrade") is None
