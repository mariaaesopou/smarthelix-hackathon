"""The service phrases the live sources offer must be the phrases profiles need, word for word."""

import importlib.util
from pathlib import Path

from pipeline.etl import vocabulary

GENERATOR = Path(__file__).resolve().parents[3] / "benchmarks/generate/generate_seed_profiles.py"


def generator():
    spec = importlib.util.spec_from_file_location("generate_seed_profiles", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_phrase_is_one_the_seeded_profiles_need():
    # Partner matching compares whole phrases, so a phrase that drifted ("SEO" for "SEO
    # optimization") would silently match nothing. The seed's needs are its archetypes' services.
    needed = {(en, el) for archetype in generator().ARCHETYPES.values() for el, en in archetype["services"]}
    pairs = {pair for services in vocabulary.OSM_KIND_SERVICES.values() for pair in services}
    pairs |= {pair for _, services in vocabulary._SKILL_RULES for pair in services}
    assert pairs <= needed, sorted(pairs - needed)


def test_a_kind_offers_both_wordings_and_an_unknown_kind_nothing():
    assert vocabulary.osm_services("accountant")[:2] == ["bookkeeping", "τήρηση βιβλίων"]
    assert vocabulary.osm_services("winery") == []


def test_skills_become_the_services_they_amount_to():
    found = vocabulary.skill_services(["Shopify", "Video Editing", "UI/UX", "Drone Photography"])
    assert found == ["online store", "ηλεκτρονικό κατάστημα", "promotional videos", "διαφημιστικά βίντεο",
                     "aerial filming", "εναέρια λήψη", "UX design", "σχεδίαση εμπειρίας χρήστη"]


def test_rules_match_whole_words_only():
    assert vocabulary.skill_services(["Rapid Prototyping"]) == ["app prototypes", "πρωτότυπα εφαρμογών"]
    assert vocabulary.skill_services(["Taxidermy", "Capital Markets", "Graphic Design"]) == []
