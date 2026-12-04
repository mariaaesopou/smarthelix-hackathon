"""The OpenStreetMap connector, without the network: Overpass is replaced by a fake `get`."""

import json
from datetime import datetime, timezone

import pytest

from pipeline.connectors.http import SourceUnavailable
from pipeline.connectors.osm import OsmConnector, pick, query, to_normalized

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
