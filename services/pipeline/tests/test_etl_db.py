"""ETL against the local compose database, inside a transaction that is rolled back.

Fails when the database is unreachable; SKIP_DB_TESTS=1 skips on purpose.
"""

import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import pytest

from pipeline.connectors.base import Mapped, Page
from pipeline.connectors.source_a import SourceAConnector, to_normalized
from pipeline.connectors.source_b import SourceBConnector
from pipeline.etl.load import erasure_key
from pipeline.etl.run import OVERLAP, run_etl

URL = os.environ.get("TEST_DATABASE_URL") or os.environ.get(
    "DATABASE_URL", "postgres://smarthelix:smarthelix_dev@127.0.0.1:5432/smarthelix")
SOURCE = "zz_test"


def raw(n: int, **change) -> dict:
    return {
        "id": f"t-{n}", "company_name": f"Zzqetl Company {n}", "category": "SME",
        "summary": "Παραδοσιακά γλυκά", "industry": "food", "location": "Κρήτη",
        "capabilities": ["pastry"], "products": ["cakes"], "looking_for": ["web development"],
        "languages": ["el"], "website": None,
        "profile_url": f"https://example.org/zz/t-{n}",
        "last_modified": f"2026-11-{10 + n:02d}T10:00:00Z",
    } | change


class FakeConnector:
    """Serves a fixed list of source A records under the test source name."""

    source = SOURCE

    def __init__(self, records, per_page=2):
        self.records, self.per_page, self.since_seen = records, per_page, []

    def pages(self, since, cursor=None):
        self.since_seen.append(since)
        rows = [r for r in self.records
                if since is None or datetime.fromisoformat(r["last_modified"]) >= since]
        for i in range(0, len(rows), self.per_page):
            nxt = i + self.per_page
            yield Page(records=rows[i:nxt], next_cursor=str(nxt) if nxt < len(rows) else None)

    def map(self, raw):
        try:
            return Mapped(record=to_normalized(raw).model_copy(update={"source": SOURCE}))
        except Exception:
            return Mapped(error="invalid")


@pytest.fixture
def conn():
    # An unreachable database FAILS these tests, so a stopped stack can never look like
    # a pass; set SKIP_DB_TESTS=1 to skip them on purpose.
    if os.environ.get("SKIP_DB_TESTS") == "1":
        pytest.skip("SKIP_DB_TESTS=1")
    try:
        c = psycopg.connect(URL)  # not autocommit: everything below is one transaction
    except psycopg.OperationalError as err:
        pytest.fail(f"database not reachable: start the stack or set SKIP_DB_TESTS=1 ({err})")
    c.execute("INSERT INTO sources (name, base_url) VALUES (%s, 'http://zz.example')", (SOURCE,))
    yield c
    c.rollback()
    c.close()


def profiles_of(conn):
    return conn.execute(
        "SELECT p.name, p.region, p.updated_at, p.skills FROM profiles p"
        " JOIN profile_sources ps ON ps.profile_id = p.id"
        " JOIN source_records sr ON sr.id = ps.source_record_id"
        " WHERE sr.source = %s ORDER BY p.name", (SOURCE,)).fetchall()


def test_first_run_creates_profiles_and_records_the_run(conn):
    result = run_etl(conn, FakeConnector([raw(1), raw(2), raw(3)]), "full")
    assert result.counts["inserted"] == 3
    assert result.counts["profiles_created"] == 3
    rows = profiles_of(conn)
    assert [r[0] for r in rows] == ["Zzqetl Company 1", "Zzqetl Company 2", "Zzqetl Company 3"]
    assert rows[0][1] == "Crete"  # cleaned to the canonical region
    assert rows[0][2] == datetime(2026, 11, 11, 10, tzinfo=timezone.utc)  # the source's updated_at
    status, watermark, counts = conn.execute(
        "SELECT status, watermark, counts FROM sync_runs WHERE id = %s", (result.run_id,)).fetchone()
    assert status == "resolved"
    assert watermark == datetime(2026, 11, 13, 10, tzinfo=timezone.utc)
    assert counts["fetched"] == 3


def test_rerun_creates_no_duplicates(conn):
    run_etl(conn, FakeConnector([raw(1), raw(2)]), "full")
    again = run_etl(conn, FakeConnector([raw(1), raw(2)]), "full")
    assert again.counts["unchanged"] == 2
    assert again.counts["profiles_created"] == again.counts["profiles_updated"] == 0
    assert len(profiles_of(conn)) == 2


def test_a_changed_record_updates_its_profile(conn):
    run_etl(conn, FakeConnector([raw(1)]), "full")
    version = conn.execute("SELECT data_version FROM pipeline_state").fetchone()[0]
    result = run_etl(conn, FakeConnector([raw(1, capabilities=["pastry", "chocolate"])]), "full")
    assert result.counts["updated"] == 1 and result.counts["profiles_updated"] == 1
    assert profiles_of(conn)[0][3] == ["pastry", "chocolate"]
    assert conn.execute("SELECT data_version FROM pipeline_state").fetchone()[0] == version + 1


def test_invalid_records_are_skipped_and_counted(conn):
    result = run_etl(conn, FakeConnector([raw(1), raw(2, category="Corporation")]), "full")
    assert (result.counts["inserted"], result.counts["invalid"]) == (1, 1)


def test_erased_records_are_not_imported(conn):
    secret = b"test-secret"
    conn.execute("INSERT INTO erasures (key_hmac) VALUES (%s)", (erasure_key(secret, SOURCE, "t-2"),))
    result = run_etl(conn, FakeConnector([raw(1), raw(2)]), "full", erasure_secret=secret)
    assert (result.counts["inserted"], result.counts["blocked"]) == (1, 1)
    assert [r[0] for r in profiles_of(conn)] == ["Zzqetl Company 1"]


def test_incremental_run_starts_from_the_last_watermark(conn):
    run_etl(conn, FakeConnector([raw(1), raw(2)]), "full")
    later = FakeConnector([raw(1), raw(2), raw(5)])
    result = run_etl(conn, later, "incremental")
    assert later.since_seen == [datetime(2026, 11, 12, 10, tzinfo=timezone.utc) - OVERLAP]
    assert result.counts["fetched"] == 2       # record 2 again (overlap) and the new record 5
    assert result.counts["inserted"] == 1
    assert len(profiles_of(conn)) == 3


# ---- partial sync: only new or changed records do any work ----

def version(conn) -> int:
    return conn.execute("SELECT data_version FROM pipeline_state").fetchone()[0]


def watermark_of(conn, run_id):
    return conn.execute("SELECT watermark FROM sync_runs WHERE id = %s", (run_id,)).fetchone()[0]


def test_incremental_without_an_earlier_run_reads_everything(conn):
    first = FakeConnector([raw(1), raw(2), raw(3)])
    result = run_etl(conn, first, "incremental")
    assert first.since_seen == [None]
    assert result.counts["inserted"] == 3


def test_an_incremental_run_with_nothing_new_changes_nothing(conn):
    run_etl(conn, FakeConnector([raw(1), raw(2)]), "full")
    before = version(conn)
    result = run_etl(conn, FakeConnector([raw(1), raw(2)]), "incremental")
    assert result.counts["fetched"] == 1 and result.counts["unchanged"] == 1  # only the overlap
    assert result.counts["profiles_created"] == result.counts["profiles_updated"] == 0
    assert version(conn) == before, "no change, so the ML jobs are not made stale"


def test_an_incremental_run_touches_only_the_changed_profile(conn):
    run_etl(conn, FakeConnector([raw(1), raw(2), raw(3)]), "full")
    before = version(conn)
    changed = raw(2, capabilities=["pastry", "chocolate"], last_modified="2026-11-20T10:00:00Z")
    result = run_etl(conn, FakeConnector([raw(1), changed, raw(3)]), "incremental")
    # record 3 comes again through the overlap and is skipped by its hash
    assert (result.counts["fetched"], result.counts["updated"], result.counts["unchanged"]) == (2, 1, 1)
    assert result.counts["profiles_updated"] == 1
    assert version(conn) == before + 1


def test_empty_incremental_runs_never_move_the_watermark_back(conn):
    first = run_etl(conn, FakeConnector([raw(1)]), "full")
    mark = watermark_of(conn, first.run_id)
    for _ in range(2):
        empty = FakeConnector([])
        result = run_etl(conn, empty, "incremental")
        assert empty.since_seen == [mark - OVERLAP]
        assert watermark_of(conn, result.run_id) == mark


def test_a_failed_run_does_not_move_the_watermark(conn):
    class Broken(FakeConnector):
        def pages(self, since, cursor=None):
            yield Page(records=[raw(5)], next_cursor="2")
            raise ConnectionError("source went away")

    first = run_etl(conn, FakeConnector([raw(1)]), "full")
    mark = watermark_of(conn, first.run_id)
    with pytest.raises(ConnectionError):
        run_etl(conn, Broken([]), "incremental")
    retry = FakeConnector([raw(1), raw(5)])
    run_etl(conn, retry, "incremental")
    assert retry.since_seen == [mark - OVERLAP], "the next run starts from the last good watermark"


def rowb(n: int, **change) -> dict:
    """A source B export row (shape of services/mock-sources/fixtures/source_b.json)."""
    return {
        "ref": f"zz-b-{n}", "fullName": f"Zzqetl Freelancer {n}", "bio": "Σχεδιάζω λογότυπα",
        "field": "design", "area": "Crete", "expertise": ["branding"], "offers": ["logo design"],
        "seeking": ["web development"], "speaks": ["el"], "homepage": None,
        "profileLink": f"https://example.org/source_b/zz-b-{n}",
        "modifiedAt": "2026-11-10T10:00:00Z", "hourlyRate": 40, "availability": "part-time",
    } | change


def test_source_b_has_no_updated_since_so_the_hash_skips_unchanged_rows(conn):
    def b(rows):
        return SourceBConnector("http://mock", get=lambda url, params=None: rows)

    run_etl(conn, b([rowb(1), rowb(2), rowb(3)]), "incremental")
    before = version(conn)
    # The whole export comes again; only row 2 really changed. Row 3's hourly rate is not
    # stored (rule 2), so it is not a change either.
    again = run_etl(conn, b([rowb(1), rowb(2, offers=["logo design", "packaging"]), rowb(3, hourlyRate=55)]),
                    "incremental")
    assert again.counts["fetched"] == 3
    assert (again.counts["unchanged"], again.counts["updated"]) == (2, 1)
    assert again.counts["profiles_updated"] == 1
    assert version(conn) == before + 1


def test_a_failed_run_is_marked_failed(conn):
    class Broken(FakeConnector):
        def pages(self, since, cursor=None):
            yield Page(records=[raw(1)], next_cursor="2")
            raise ConnectionError("source went away")

    with pytest.raises(ConnectionError):
        run_etl(conn, Broken([]), "full")
    status, error, counts = conn.execute(
        "SELECT status, error_code, counts FROM sync_runs WHERE source = %s", (SOURCE,)).fetchone()
    assert (status, error) == ("failed", "ConnectionError")
    assert counts["inserted"] == 1  # the first page was committed before the failure


def queued_row(conn, source=SOURCE, mode="full") -> str:
    """The row POST /sync inserts before it adds the job."""
    return conn.execute("INSERT INTO sync_runs (source, mode, status) VALUES (%s, %s, 'queued') RETURNING id::text",
                        (source, mode)).fetchone()[0]


def runs_of(conn):
    return conn.execute("SELECT count(*) FROM sync_runs WHERE source = %s", (SOURCE,)).fetchone()[0]


def test_a_queued_row_is_continued_not_duplicated(conn):
    row_id = queued_row(conn)
    result = run_etl(conn, FakeConnector([raw(1), raw(2)]), "full", sync_run_id=row_id)
    assert result.run_id == row_id
    assert runs_of(conn) == 1
    status, counts, started, finished = conn.execute(
        "SELECT status, counts, started_at, finished_at FROM sync_runs WHERE id = %s", (row_id,)).fetchone()
    assert status == "resolved" and counts["fetched"] == 2
    assert started is not None and finished is not None


def test_a_retry_after_failure_reuses_the_same_row(conn):
    class Broken(FakeConnector):
        def pages(self, since, cursor=None):
            raise ConnectionError("source went away")
            yield  # pragma: no cover

    row_id = queued_row(conn)
    with pytest.raises(ConnectionError):
        run_etl(conn, Broken([]), "full", sync_run_id=row_id)
    assert conn.execute("SELECT status FROM sync_runs WHERE id = %s", (row_id,)).fetchone()[0] == "failed"

    result = run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=row_id)  # BullMQ retry
    assert result.run_id == row_id and runs_of(conn) == 1
    status, error = conn.execute("SELECT status, error_code FROM sync_runs WHERE id = %s", (row_id,)).fetchone()
    assert status == "resolved" and error is None  # the earlier failure is cleared


def test_an_import_that_died_while_resolving_can_be_finished_by_its_retry(conn):
    row_id = queued_row(conn)
    run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=row_id)
    conn.execute("UPDATE sync_runs SET status = 'etl_done', finished_at = NULL WHERE id = %s", (row_id,))
    result = run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=row_id)  # the sweep's repair
    assert result.counts["unchanged"] == 1 and result.counts.get("inserted", 0) == 0
    assert conn.execute("SELECT status FROM sync_runs WHERE id = %s", (row_id,)).fetchone()[0] == "resolved"


def test_an_import_names_its_connection_after_its_run_so_the_sweep_sees_it_alive(conn):
    from pipeline.constants import ETL_CONNECTION_PREFIX

    result = run_etl(conn, FakeConnector([raw(1)]), "full")  # by hand: no BullMQ job
    assert conn.execute("SHOW application_name").fetchone()[0] == ETL_CONNECTION_PREFIX + result.run_id


def test_an_unusable_sync_run_id_is_permanent(conn):
    from uuid import uuid4

    from pipeline.errors import PermanentError

    with pytest.raises(PermanentError):  # unknown id
        run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=str(uuid4()))
    conn.execute("INSERT INTO sources (name, base_url) VALUES ('zz_other', 'http://zz.example')")
    other = queued_row(conn, source="zz_other")
    with pytest.raises(PermanentError):  # another source's row
        run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=other)
    done = queued_row(conn)
    run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=done)
    with pytest.raises(PermanentError):  # already resolved
        run_etl(conn, FakeConnector([raw(1)]), "full", sync_run_id=done)


# ---- cross-source deduplication (resolution/dedup.py) ----

OTHER = "zz_other"


class OtherConnector(FakeConnector):
    """A second source, so records can come from different sources."""

    source = OTHER

    def map(self, raw):
        mapped = super().map(raw)
        if mapped.record is not None:
            mapped.record = mapped.record.model_copy(update={"source": OTHER})
        return mapped


def rawb(n: int, **change) -> dict:
    """The same shape as raw(), with ids and urls that cannot clash with the first source."""
    return raw(n, id=f"u-{n}", profile_url=f"https://example.org/zz/u-{n}", **change)


def sync(conn, records_a=(), records_b=()):
    """One run per source, source A then B, like two syncs one after the other."""
    conn.execute("INSERT INTO sources (name, base_url) VALUES (%s, 'http://zz2.example') ON CONFLICT DO NOTHING", (OTHER,))
    out = []
    if records_a:
        out.append(run_etl(conn, FakeConnector(list(records_a)), "full"))
    if records_b:
        out.append(run_etl(conn, OtherConnector(list(records_b)), "full"))
    return out


def live(conn, like="Zzqetl%"):
    return conn.execute(
        "SELECT id, name, type, region, skills, merged_into, website FROM profiles"
        " WHERE name ILIKE %s ORDER BY name, id", (like,)).fetchall()


def visible(conn, like="Zzqetl%"):
    return [p for p in live(conn, like) if p[5] is None]


def test_same_name_and_region_from_two_sources_become_one_profile(conn):
    _, second = sync(conn, [raw(1)], [rawb(1, company_name="ZZQETL  company 1.", location="Κρήτη")])
    assert second.counts["profiles_merged"] == 1
    assert len(live(conn)) == 2 and len(visible(conn)) == 1
    survivor = visible(conn)[0][0]
    rows = conn.execute("SELECT match_method, confidence FROM profile_sources ps JOIN source_records sr"
                        " ON sr.id = ps.source_record_id WHERE ps.profile_id = %s", (survivor,)).fetchall()
    # which profile survives a tie is arbitrary (smaller id), so only the pair of methods is fixed
    assert sorted(r[0] for r in rows) == ["name_region", "new"]
    assert [r[1] for r in rows if r[0] == "name_region"] == [pytest.approx(0.8)]
    assert conn.execute("SELECT count(*) FROM profiles WHERE merged_into = %s", (survivor,)).fetchone()[0] == 1


def test_a_company_form_matches_with_or_without_dots(conn):
    sync(conn, [raw(1, company_name="Zzqetl Bakery ΑΕ"), raw(2, company_name="Zzqetl Studio SA")],
         [rawb(1, company_name="Zzqetl Bakery Α.Ε."), rawb(2, company_name="ZZQETL Studio S.A.")])
    assert len(visible(conn)) == 2, "each pair is one profile, with or without the dots"


def test_greek_accents_case_and_punctuation_do_not_make_two_businesses(conn):
    sync(conn,
         [raw(1, company_name="Ζαχαροπλαστείο Zzqetl Ήλιος"), raw(2, company_name="Φούρνος Zzqetl - Μαρία")],
         [rawb(1, company_name="ΖΑΧΑΡΟΠΛΑΣΤΕΙΟ ZZQETL ΗΛΙΟΣ"), rawb(2, company_name="φουρνος zzqetl, μαρια!")])
    assert len(visible(conn, "%zzqetl%")) == 2, "accented/unaccented, upper/lower and punctuation all match"


def test_a_one_word_name_merges_only_with_the_same_website(conn):
    # Found with live data: Freelancer.com shows many people by first name only ("Sotiris").
    sync(conn, [raw(1, company_name="Zzqetlsotiris"), raw(2, company_name="Zzqetlnik", website="https://nik.example.org/")],
         [rawb(1, company_name="Zzqetlsotiris"), rawb(2, company_name="Zzqetlnik", website="https://www.nik.example.org/about")])
    names = [p[1] for p in visible(conn)]
    assert names.count("Zzqetlsotiris") == 2, "one word and no shared website: two different people"
    assert names.count("Zzqetlnik") == 1, "one word but the same website domain: one business"


def test_a_name_that_differs_by_a_real_word_is_not_merged(conn):
    sync(conn, [raw(1, company_name="Zzqetl Bakery North")], [rawb(1, company_name="Zzqetl Bakery South")])
    assert len(visible(conn)) == 2


def test_the_business_type_wins_whatever_the_arrival_order(conn):
    startup = {"category": "Startup"}
    sync(conn, [raw(1, **startup)], [rawb(1)])           # young entrepreneur first, then an SME
    assert [p[2] for p in visible(conn)] == ["sme"]
    sync(conn, [raw(2)], [rawb(2, **startup)])           # SME first, then a young entrepreneur
    assert [p[2] for p in visible(conn, "Zzqetl Company 2")] == ["sme"]


def test_the_merged_profile_keeps_what_both_sources_know(conn):
    sync(conn, [raw(1, capabilities=["pastry"], website=None)],
         [rawb(1, capabilities=["pastry", "chocolate"], website="https://choc.example.gr")])
    (profile,) = visible(conn)
    assert profile[4] == ["pastry", "chocolate"]          # union, order kept, no duplicates
    assert profile[6] == "https://choc.example.gr/"      # a gap in the primary is filled


def test_other_region_no_region_or_the_same_source_are_not_merged(conn):
    sync(conn, [raw(1), raw(2), raw(3, id="t-3b", profile_url="https://example.org/zz/t-3b", company_name="Zzqetl Company 1")],
         [rawb(1, location="Αττική"), rawb(2, location=None)])
    assert len(visible(conn)) == 5, "different region, unknown region and a same-source twin all stay apart"


def test_a_third_source_joins_the_survivor_and_nothing_is_chained(conn):
    third = "zz_third"
    conn.execute("INSERT INTO sources (name, base_url) VALUES (%s, 'http://zz3.example')", (third,))

    class Third(OtherConnector):
        source = third

        def map(self, raw):
            mapped = FakeConnector.map(self, raw)
            mapped.record = mapped.record.model_copy(update={"source": third})
            return mapped

    sync(conn, [raw(1)], [rawb(1)])
    run_etl(conn, Third([raw(1, id="v-1", profile_url="https://example.org/zz/v-1")]), "full")
    (survivor,) = visible(conn)
    assert conn.execute("SELECT count(*) FROM profile_sources WHERE profile_id = %s", (survivor[0],)).fetchone()[0] == 3
    assert {p[5] for p in live(conn) if p[5]} == {survivor[0]}, "every merged profile points straight at the survivor"


def test_running_again_changes_nothing(conn):
    sync(conn, [raw(1)], [rawb(1)])
    before = (live(conn), conn.execute("SELECT data_version FROM pipeline_state").fetchone()[0])
    again = sync(conn, [raw(1)], [rawb(1)])
    assert all(r.counts["profiles_merged"] == 0 and r.counts["profiles_created"] == 0 for r in again)
    assert (live(conn), conn.execute("SELECT data_version FROM pipeline_state").fetchone()[0]) == before


def test_a_change_in_one_source_keeps_what_the_other_contributed(conn):
    sync(conn, [raw(1, capabilities=["pastry"])], [rawb(1, capabilities=["chocolate"])])
    run_etl(conn, FakeConnector([raw(1, capabilities=["pastry", "baking"], last_modified="2026-11-20T10:00:00Z")]), "full")
    (profile,) = visible(conn)
    assert profile[4] == ["pastry", "baking", "chocolate"]


def test_matching_websites_raise_the_confidence_and_platform_pages_do_not(conn):
    sync(conn, [raw(1, website="https://www.same.example.gr"), raw(2, website="https://facebook.com/page")],
         [rawb(1, website="https://same.example.gr/about"), rawb(2, website="https://facebook.com/page")])
    rows = dict(conn.execute(
        "SELECT p.name, ps.confidence FROM profile_sources ps JOIN profiles p ON p.id = ps.profile_id"
        " WHERE ps.match_method = 'name_region' AND p.name LIKE 'Zzqetl%'").fetchall())
    assert rows["Zzqetl Company 1"] == pytest.approx(0.9)
    assert rows["Zzqetl Company 2"] == pytest.approx(0.8)


def test_two_own_different_websites_are_not_merged_but_a_missing_one_is(conn):
    sync(conn, [raw(1, website="https://one.example.gr"), raw(2, website="https://one.example.gr"),
                raw(3, website="https://www.three.example.gr")],
         [rawb(1, website="https://two.example.gr"), rawb(2, website=None),
          rawb(3, website="https://three.example.gr/about")])
    names = [p[1] for p in visible(conn)]
    assert names.count("Zzqetl Company 1") == 2, "same name and region, different own domains: two businesses"
    assert names.count("Zzqetl Company 2") == 1, "one side without a website still merges"
    assert names.count("Zzqetl Company 3") == 1, "the same domain still merges"


# ---- the planted pairs: both mock sources synced, merges compared with the ground truth ----

REPO = Path(__file__).parents[3]
FIXTURES = REPO / "services/mock-sources/fixtures"
PAIRS = REPO / "benchmarks/ground_truth/dedup_pairs.csv"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_the_planted_pairs_merge_exactly_as_the_ground_truth_says(conn):
    a_rows, b_rows = fixture("source_a.json"), fixture("source_b.json")
    # This test syncs the real source names, so drop any rows of theirs already in the database
    # (rolled back below). Merged profiles have no records of their own: they go with their survivor.
    owned = ("SELECT ps.profile_id FROM profile_sources ps JOIN source_records sr ON sr.id = ps.source_record_id"
             " WHERE sr.source IN ('source_a', 'source_b')")
    conn.execute(f"DELETE FROM profiles WHERE id IN ({owned}) OR merged_into IN ({owned})")
    conn.execute("DELETE FROM source_records WHERE source IN ('source_a', 'source_b')")
    run_etl(conn, SourceAConnector("http://mock", get=lambda url, params=None: {"data": a_rows, "next_page": None}), "full")
    run_etl(conn, SourceBConnector("http://mock", get=lambda url, params=None: b_rows), "full")

    profile_of = dict(conn.execute(
        "SELECT sr.source_id, ps.profile_id FROM profile_sources ps"
        " JOIN source_records sr ON sr.id = ps.source_record_id"
        " WHERE sr.source IN ('source_a', 'source_b')").fetchall())
    pairs = list(csv.DictReader(PAIRS.open(encoding="utf-8")))
    merged = {p["pair_id"]: profile_of[p["source_id_a"]] == profile_of[p["source_id_b"]] for p in pairs}

    missed = [p["pair_id"] for p in pairs if p["same_business"] == "true" and not merged[p["pair_id"]]]
    wrongly = [p["pair_id"] for p in pairs if p["same_business"] == "false" and merged[p["pair_id"]]]
    assert not missed, f"same business but not merged: pairs {missed}"
    assert not wrongly, f"different businesses but merged: pairs {wrongly}"
    shared = len(profile_of) - len(set(profile_of.values()))
    assert shared == sum(p["same_business"] == "true" for p in pairs), "a merge outside the planted pairs"


# ---- seeded profiles: the seed stores raw = '{}' for every source record ----

def seed_profile(conn, name="Zzqetl Seeded", region="Crete", skills=("welding",), website=None):
    """What the dev seed leaves behind: a profile, its record with empty raw, and the link between them."""
    pid = conn.execute(
        "INSERT INTO profiles (type, name, description, sector, region, skills, services, needs, languages, website)"
        " VALUES ('sme', %s, 'seeded', 'crafts', %s, %s, '{}', '{}', '{el}', %s) RETURNING id",
        (name, region, list(skills), website)).fetchone()[0]
    rid = conn.execute(
        "INSERT INTO source_records (source, source_id, raw, hash, resolved_hash, original_url)"
        " VALUES (%s, 'seed-1', '{}', 'seedhash', 'seedhash', 'https://example.org/zz/seed-1') RETURNING id",
        (SOURCE,)).fetchone()[0]
    conn.execute("INSERT INTO profile_sources (source_record_id, profile_id, match_method, confidence)"
                 " VALUES (%s, %s, 'new', 1)", (rid, pid))
    return pid, rid


def test_merging_with_a_seeded_profile_does_not_crash_and_keeps_its_data(conn):
    pid, rid = seed_profile(conn)
    sync(conn, [], [rawb(1, company_name="Zzqetl Seeded", capabilities=["pastry"])])   # source B matches it
    (profile,) = visible(conn, "Zzqetl Seeded")
    assert sorted(profile[4]) == ["pastry", "welding"], "the seeded profile's own skills survive the merge"
    raw = conn.execute("SELECT raw FROM source_records WHERE id = %s", (rid,)).fetchone()[0]
    assert raw["name"] == "Zzqetl Seeded" and raw["skills"] == ["welding"], "its empty raw is backfilled"
    assert conn.execute("SELECT count(*) FROM profile_sources WHERE profile_id = %s", (profile[0],)).fetchone()[0] == 2


def test_a_change_after_such_a_merge_still_keeps_the_seeded_skills(conn):
    seed_profile(conn)
    sync(conn, [], [rawb(1, company_name="Zzqetl Seeded", capabilities=["pastry"])])
    run_etl(conn, OtherConnector([rawb(1, company_name="Zzqetl Seeded", capabilities=["pastry", "baking"],
                                       last_modified="2026-11-25T10:00:00Z")]), "full")
    (profile,) = visible(conn, "Zzqetl Seeded")
    assert sorted(profile[4]) == ["baking", "pastry", "welding"]


def test_a_record_without_data_never_crashes_a_rebuild(conn):
    from pipeline.resolution.dedup import rebuild_profile

    pid, _ = seed_profile(conn, name="Zzqetl Empty")
    before = conn.execute("SELECT name, skills FROM profiles WHERE id = %s", (pid,)).fetchone()
    rebuild_profile(conn, pid)  # its only record has raw = '{}': nothing to rebuild from, nothing lost
    assert conn.execute("SELECT name, skills FROM profiles WHERE id = %s", (pid,)).fetchone() == before
