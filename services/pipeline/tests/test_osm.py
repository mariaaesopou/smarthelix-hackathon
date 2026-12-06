"""The OpenStreetMap connector, without the network: Overpass is replaced by a fake `get`."""

import json
from datetime import datetime, timezone

import pytest

from pipeline.connectors.http import SourceUnavailable
from pipeline.connectors.osm import OsmConnector, is_generic_name, pick, query, to_normalized
from pipeline.etl.load import record_hash

# One element roughly as Overpass returns it with `out center meta`, private tags included.
NODE = {
    "type": "node", "id": 1000001, "lat": 38.246, "lon": 21.735,
    "timestamp": "2026-11-20T10:00:00Z", "version": 4, "changeset": 1, "user": "some_mapper", "uid": 4242,
    "tags": {
        "office": "accountant", "name": "  Λογιστικό  Γραφείο Παπαδόπουλος ", "addr:city": "Πάτρα",
        "addr:street": "Μαιζώνος", "phone": "+30 2610 000000", "email": "info@example.org",
        "contact:mobile": "+30 690 0000000", "website": "https://example.org/", "opening_hours": "Mo-Fr 09:00-17:00",
    },
}
WAY = {
    "type": "way", "id": 77, "center": {"lat": 35.34, "lon": 25.13}, "timestamp": "2026-01-05T08:00:00Z",
    "tags": {"craft": "winery", "name": "Οινοποιείο Κρήτης", "description": "Family winery since 1950."},
}


def element(**tags):
    return {**NODE, "tags": {"name": "Test business", **tags}}


def test_maps_and_cleans_an_office():
    r = to_normalized(pick(NODE))
    assert (r.source, r.source_id, r.type) == ("osm", "node/1000001", "sme")
    assert str(r.original_url) == "https://www.openstreetmap.org/node/1000001"
    assert r.name == "Λογιστικό Γραφείο Παπαδόπουλος"
    assert (r.sector, r.region) == ("finance", "Western Greece")
    assert r.services == ["accounting", "bookkeeping", "τήρηση βιβλίων", "tax filing",
                          "υποβολή φορολογικών δηλώσεων", "company registration", "σύσταση εταιρείας"]
    assert str(r.website) == "https://example.org/" and r.needs == [] and r.description == ""
    assert r.source_updated_at == datetime(2026, 11, 20, 10, tzinfo=timezone.utc)


def test_a_way_uses_its_centre_and_a_craft_its_kind():
    r = to_normalized(pick(WAY))
    assert (r.source_id, r.region, r.sector, r.services) == ("way/77", "Crete", "food", ["wine"])
    assert r.description == "Family winery since 1950."


def test_phones_emails_and_the_editor_never_leave_the_page():
    picked = pick(NODE)
    text = json.dumps(picked, ensure_ascii=False)
    for private in ("2610", "690", "info@example.org", "some_mapper", "4242", "Μαιζώνος", "opening"):
        assert private not in text
    stored = json.dumps(to_normalized(picked).model_dump(mode="json"), ensure_ascii=False)
    assert "38.246" not in stored and "21.735" not in stored, "coordinates only place the region"


@pytest.mark.parametrize(("tags", "reason"), [
    ({"office": "government"}, "skipped: not a business (office=government)"),
    ({"office": "diplomatic"}, "skipped: not a business (office=diplomatic)"),
    ({"office": "yes"}, "skipped: not a business (office=yes)"),
    ({"craft": "yes"}, "skipped: not a business (craft=yes)"),
])
def test_non_businesses_are_skipped_with_a_reason(tags, reason):
    assert OsmConnector(get=None).map(pick(element(**tags))).error == reason


def test_unlisted_kinds_offer_their_own_kind():
    assert to_normalized(pick(element(craft="sun_protection"))).services == ["sun protection"]
    assert to_normalized(pick(element(craft="sun_protection"))).sector == "crafts"
    assert to_normalized(pick(element(office="water_utility"))).sector is None


def test_a_record_without_a_name_is_invalid_and_names_no_values():
    mapped = OsmConnector(get=None).map(pick({**NODE, "tags": {"office": "it"}}))
    assert mapped.error == "invalid: name"


def test_an_incremental_run_asks_only_for_newer_edits():
    since = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    assert query(since).count('(newer:"2026-11-01T12:00:00Z")') == 2
    assert "newer" not in query(None)


class FakeOverpass:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.urls = []

    def __call__(self, url, params, **kwargs):
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_busy_server_or_an_answer_cut_short_moves_on_to_the_next_server():
    fake = FakeOverpass(
        SourceUnavailable("502"),
        {"elements": [NODE], "remark": "runtime error: Query timed out in \"query\" at line 1"},
        {"elements": [NODE, WAY]},
    )
    connector = OsmConnector(urls=["a", "b", "c"], get=fake)
    pages = list(connector.pages(None))
    assert fake.urls == ["a", "b", "c"]
    assert [r["id"] for r in pages[0].records] == ["way/77", "node/1000001"], "oldest edit first"


def test_when_every_server_fails_the_run_is_retried_later():
    connector = OsmConnector(urls=["a", "b"], get=FakeOverpass(ValueError("not JSON"), SourceUnavailable("503")))
    with pytest.raises(SourceUnavailable, match="no Overpass server answered"):
        list(connector.pages(None))


def test_pages_resume_from_the_cursor_and_respect_the_ceiling():
    elements = [{**NODE, "id": i} for i in range(1, 8)]
    connector = OsmConnector(urls=["a"], page_size=2, max_profiles=5, get=FakeOverpass({"elements": elements}))
    pages = list(connector.pages(None, cursor="2"))
    assert [[r["id"] for r in p.records] for p in pages] == [["node/3", "node/4"], ["node/5"]]
    assert [p.next_cursor for p in pages] == ["4", None]


def stamped(i, when):
    return {**NODE, "id": i, "timestamp": when}


def test_a_capped_run_takes_the_oldest_edits_so_the_next_run_brings_the_rest():
    # Marios's review: by id, a capped run took node/1 (edited in November), its watermark
    # jumped to November, and node/2 and node/3 (edited earlier) never came in a later run.
    elements = [stamped(1, "2026-11-20T10:00:00Z"), stamped(2, "2026-01-05T08:00:00Z"),
                stamped(3, "2026-03-01T08:00:00Z")]
    capped = OsmConnector(urls=["a"], max_profiles=2, get=FakeOverpass({"elements": elements}))
    first = [r for p in capped.pages(None) for r in p.records]
    assert [r["id"] for r in first] == ["node/2", "node/3"]
    watermark = max(to_normalized(r).source_updated_at for r in first)
    assert watermark == datetime(2026, 3, 1, 8, tzinfo=timezone.utc), "node/1 is newer: the next run asks for it"


def test_a_ceiling_of_zero_means_no_ceiling(monkeypatch):
    monkeypatch.setenv("OSM_MAX_PROFILES", "0")
    assert OsmConnector(urls=["a"]).max_profiles is None


# ---------------------------------------------------------------- chains: one profile each

def branch(osm_id, **tags):
    """One branch of a chain, as Overpass returns it: its own id, edit time, city and page."""
    return {**NODE, "id": osm_id, "tags": {"office": "company", **tags}}


DEI_ATHENS = branch(1, name="ΔΕΗ Αθήνα", brand="ΔΕΗ", **{"brand:wikidata": "Q1", "addr:city": "Αθήνα",
                                                       "website": "https://www.dei.gr/el/branch/athens"},
                    )
DEI_PATRAS = {**branch(2, name="ΔΕΗ Κέντρο Πάτρας", brand="ΔΕΗ", **{"brand:wikidata": "Q1", "addr:city": "Πάτρα",
                                                                 "website": "https://www.dei.gr/el/branch/patra"}),
              "timestamp": "2026-12-01T09:00:00Z"}


def test_every_branch_of_a_chain_is_one_record_named_by_the_brand():
    a, b = to_normalized(pick(DEI_ATHENS)), to_normalized(pick(DEI_PATRAS))
    assert a.model_dump(mode="json") == b.model_dump(mode="json")      # the branch seen last changes nothing
    assert (a.source, a.source_id, a.name, a.type) == ("osm", "chain/Q1", "ΔΕΗ", "sme")
    assert str(a.original_url) == "https://www.openstreetmap.org/search?query=%CE%94%CE%95%CE%97"
    # only the brand: no region, description, website, sector, services or timestamp
    assert (a.region, a.description, a.source_updated_at) == (None, "", None)
    assert (a.website, a.sector, a.services) == (None, None, [])


def test_a_chain_record_keeps_the_same_hash_whichever_branch_came_last():
    assert (record_hash(to_normalized(pick(DEI_ATHENS)).model_dump(mode="json"))
            == record_hash(to_normalized(pick(DEI_PATRAS)).model_dump(mode="json")))


def test_branches_that_differ_in_website_or_kind_still_give_the_same_record():
    # One branch lists a site and is a company, the other lists none and is a telecommunication office:
    # whichever an incremental run sees, the chain record must not change (or it would start an ML batch).
    a = to_normalized(pick(branch(20, name="ΟΤΕ 1", brand="ΟΤΕ", website="https://www.cosmote.gr/shop/1",
                                  **{"brand:wikidata": "Q9"})))
    b = to_normalized(pick({**branch(21, name="ΟΤΕ 2", brand="ΟΤΕ", **{"brand:wikidata": "Q9"}),
                            "tags": {"office": "telecommunication", "name": "ΟΤΕ 2", "brand": "ΟΤΕ",
                                     "brand:wikidata": "Q9"}}))
    assert a.model_dump(mode="json") == b.model_dump(mode="json")
    assert record_hash(a.model_dump(mode="json")) == record_hash(b.model_dump(mode="json"))


def test_an_independent_business_keeps_its_kind_and_website():
    r = to_normalized(pick(branch(22, name="Alpha Telecom", office="telecommunication", website="https://a.gr/x")))
    assert (r.sector, r.services, str(r.website)) == ("it_services", ["telecommunications"], "https://a.gr/x")


def test_a_wikidata_id_joins_spellings_of_one_brand_and_splits_two_brands():
    dei = to_normalized(pick(branch(3, name="x", brand="DEI", **{"brand:wikidata": "q1"})))
    other = to_normalized(pick(branch(4, name="x", brand="ΟΤΕ", **{"brand:wikidata": "Q2"})))
    assert dei.source_id == "chain/Q1" and other.source_id == "chain/Q2"


@pytest.mark.parametrize("brand", ["l'artigiano", "L’Artigiano", "  L ARTIGIANO "])
def test_without_wikidata_the_folded_brand_text_names_the_chain(brand):
    r = to_normalized(pick(branch(5, name="L'Artigiano Κηφισιά", brand=brand, **{"brand:wikidata": "not-an-id"})))
    assert r.source_id == "chain/l-artigiano"


def test_a_business_without_a_brand_stays_one_record_of_its_own():
    for tags in ({}, {"brand": "  "}, {"brand:wikidata": "Q1"}):  # a wikidata id alone names no chain
        r = to_normalized(pick(branch(6, name="Alpha Photo", **tags)))
        assert (r.source_id, r.name) == ("node/6", "Alpha Photo")
        assert r.source_updated_at is not None


def test_a_chain_branch_of_a_skipped_kind_is_still_skipped():
    mapped = OsmConnector(get=None).map(pick({**DEI_ATHENS, "tags": {**DEI_ATHENS["tags"], "office": "government"}}))
    assert mapped.error == "skipped: not a business (office=government)"


def test_only_the_brand_tags_are_kept_not_the_operator():
    picked = pick(branch(7, name="x", brand="ΟΤΕ", operator="Some Franchisee SA", **{"operator:wikidata": "Q9"}))
    assert (picked["brand"], picked["brand_wikidata"]) == ("ΟΤΕ", None)
    assert "Franchisee" not in json.dumps(picked) and "Q9" not in json.dumps(picked)


# ---------------------------------------------------------------- generic names

@pytest.mark.parametrize("name", [
    "Λογιστικό-φοροτεχνικό γραφείο", "Λογιστικό γραφείο", "ΛΟΓΙΣΤΙΚΟ ΓΡΑΦΕΙΟ", "Λογιστής",
    "Γραφείο Μηχανικών και Αρχιτεκτόνων", "Accounting office", "Law Office", "Accountant",
    "Κτηματομεσιτικό γραφείο", "Συμβολαιογραφείο", "Φούρνος", "Ταχυμεταφορές",
    "Λογιστικό γραφείο ΟΕ", "Τεχνική Εταιρεία ΑΕ", "Λογιστικό γραφείο Ο.Ε.", "Λογιστικό γραφείο Ι.Κ.Ε.",
    "Μεσιτικό γραφείο", "Δικηγορικό γραφείο", "Ταξιδιωτικό γραφείο", "Architects", "Law Offices",
])
def test_a_name_that_only_says_what_the_business_is_is_skipped(name):
    mapped = OsmConnector(get=None).map(pick(branch(8, name=name, office="accountant")))
    assert mapped.error == "skipped: generic name: it only says what the business is" and mapped.record is None


@pytest.mark.parametrize("name", [
    "Λογιστικό γραφείο Παπαδόπουλος",   # a surname tells it apart
    "Άλφα Λογιστική", "Alpha Accounting", "Τεχνική Εταιρεία Κρήτης", "Taxi Express",
    "Consultech", "Designature", "TravelIdea",   # a brand that merely starts with a generic word
    "2 architects", "Λογιστικό γραφείο 2",   # a number tells it apart
    "Λογιστικό γραφείο Παπαδόπουλος ΟΕ", "Alpha ΙΚΕ", "Φούρνος Καλαμάτας",   # a legal form tells nothing
])
def test_a_name_with_something_distinctive_is_kept(name):
    assert OsmConnector(get=None).map(pick(branch(9, name=name, office="accountant"))).record.name == name


def test_the_word_of_the_businesss_own_kind_is_generic_for_that_kind_only():
    assert is_generic_name("Winery", "winery") and not is_generic_name("Winery", "accountant")
    assert is_generic_name("Οινοποιείο", "winery")      # by its stem, whatever its ending
    assert not is_generic_name("Winery Alpha", "winery")


def test_no_word_at_all_is_not_generic():
    assert not is_generic_name("") and not is_generic_name("και του") and not is_generic_name("ΙΚΕ")


def test_a_chain_whose_brand_is_generic_is_skipped_too():
    mapped = OsmConnector(get=None).map(pick(branch(10, name="x", brand="Λογιστικό γραφείο")))
    assert mapped.error and mapped.error.startswith("skipped: generic name")
