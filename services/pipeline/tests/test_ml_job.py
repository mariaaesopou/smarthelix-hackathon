"""The `ml` batch job against the Compose Postgres, with fake compute functions.

The real validators run on what the fake computes write over JDBC; only the Spark ML work
itself is faked (it is Role 2's, tested in services/ml). Each test leaves the database as found.
"""

import argparse
import dataclasses
import os

import psycopg
import pytest

from pipeline.errors import PermanentError, RetryableError
from pipeline.spark_jobs import ml
from pipeline.spark_jobs.kinds import default_kinds

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="DATABASE_URL not set")

KINDS = ("similarity", "matching", "clustering")


def args(**kw):
    return argparse.Namespace(**({"batch_id": None, "kinds": None, "force": True, "k": 5} | kw))


def two_ids(profiles):
    rows = profiles.select("id").limit(2).collect()
    return rows[0]["id"], rows[1]["id"]


def fake_similarity(profiles, params):
    a, b = two_ids(profiles)
    return profiles.sparkSession.createDataFrame(
        [(a, b, 1, 0.9), (b, a, 1, 0.9)], "profile_id string, similar_id string, rank int, score float"), {}


def fake_matching(profiles, params, score=0.8, reasons='{"matched_needs": ["seo"]}'):
    a, b = two_ids(profiles)
    return profiles.sparkSession.createDataFrame(
        [(a, b, 1, score, reasons)], "profile_id string, partner_id string, rank int, score float, reasons string"), {}


def fake_clustering(profiles, params, label="design · branding"):
    a, b = two_ids(profiles)
    return profiles.sparkSession.createDataFrame(
        [(a, 0, label), (b, 1, "software · it")], "profile_id string, cluster_id int, label string"), {"k": 2}


def fakes(**override):
    compute = {"similarity": fake_similarity, "matching": fake_matching, "clustering": fake_clustering} | override
    return [dataclasses.replace(k, compute=compute[k.name]) for k in default_kinds(5)]


@pytest.fixture
def db():
    conn = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    runs = [r[0] for r in conn.execute("SELECT id FROM ml_runs")]
    batches = [r[0] for r in conn.execute("SELECT id FROM ml_batches")]
    pointers = dict(conn.execute("SELECT kind, run_id FROM ml_current").fetchall())
    # New data: every kind is stale whatever the dev database's real runs say (rule 11).
    version = conn.execute("UPDATE pipeline_state SET data_version = data_version + 1 RETURNING data_version").fetchone()[0] - 1
    yield conn
    conn.execute("UPDATE pipeline_state SET data_version = %s", (version,))
    for kind in KINDS:
        if kind in pointers:
            conn.execute("UPDATE ml_current SET run_id = %s WHERE kind = %s", (pointers[kind], kind))
        else:
            conn.execute("DELETE FROM ml_current WHERE kind = %s", (kind,))
    conn.execute("DELETE FROM ml_runs WHERE id <> ALL(%s)", (runs,))
    conn.execute("DELETE FROM ml_batches WHERE id <> ALL(%s)", (batches,))
    conn.close()


def new_runs(db, before):
    return db.execute("SELECT kind, status, batch_id, data_version FROM ml_runs WHERE id <> ALL(%s) ORDER BY started_at",
                      (before,)).fetchall()


def snapshot(db):
    return [r[0] for r in db.execute("SELECT id FROM ml_runs")]


def test_all_kinds_run_in_one_batch_on_one_data_version(db):
    before = snapshot(db)
    version = db.execute("SELECT data_version FROM pipeline_state").fetchone()[0]
    ml.run(args(), kinds=fakes())

    rows = new_runs(db, before)
    assert [r[0] for r in rows] == list(KINDS)
    assert {r[1] for r in rows} == {"succeeded"}
    assert len({r[2] for r in rows}) == 1, "all kinds belong to one batch"
    assert {r[3] for r in rows} == {version}, "all runs are stamped with the version read before loading"
    batch = db.execute("SELECT status FROM ml_batches WHERE id = %s", (rows[0][2],)).fetchone()[0]
    assert batch == "succeeded"
    for kind in KINDS:
        pointer = db.execute("SELECT r.status, r.batch_id FROM ml_current c JOIN ml_runs r ON r.id = c.run_id"
                             " WHERE c.kind = %s AND r.id <> ALL(%s)", (kind, before)).fetchone()
        assert pointer is not None, f"ml_current for {kind} must point at the new run"


def test_a_failing_kind_does_not_block_the_others_and_a_retry_redoes_only_it(db):
    def boom(profiles, params):
        raise RuntimeError("spark exploded")

    before = snapshot(db)
    with pytest.raises(RetryableError, match="clustering"):
        ml.run(args(), kinds=fakes(clustering=boom))
    rows = new_runs(db, before)
    assert {k: s for k, s, *_ in rows} == {"similarity": "succeeded", "matching": "succeeded", "clustering": "failed"}
    assert db.execute("SELECT status FROM ml_batches WHERE id = %s", (rows[0][2],)).fetchone()[0] == "failed"

    # BullMQ retries the same job: the two fresh kinds are skipped, only clustering runs again.
    mid = snapshot(db)
    ml.run(args(force=False), kinds=fakes())
    again = new_runs(db, mid)
    assert [(k, s) for k, s, *_ in again] == [("clustering", "succeeded")]


def test_when_everything_is_fresh_nothing_is_created(db):
    ml.run(args(), kinds=fakes())
    runs, batches = snapshot(db), db.execute("SELECT count(*) FROM ml_batches").fetchone()[0]
    ml.run(args(force=False), kinds=fakes())
    assert snapshot(db) == runs
    assert db.execute("SELECT count(*) FROM ml_batches").fetchone()[0] == batches


def test_permanent_failures_alone_are_permanent(db):
    def empty_vocab(profiles, params):
        raise ValueError("empty vocabulary")

    with pytest.raises(PermanentError, match="clustering"):
        ml.run(args(kinds="clustering"), kinds=fakes(clustering=empty_vocab))


@pytest.mark.parametrize("kind,compute,message", [
    ("matching", lambda p, params: fake_matching(p, params, score=1.5), "within 0..1"),
    ("matching", lambda p, params: fake_matching(p, params, reasons='{"matched_needs": []}'), "explain nothing"),
    ("clustering", lambda p, params: fake_clustering(p, params, label=" "), "empty label"),
])
def test_the_validators_reject_bad_rows_and_leave_the_old_results(db, kind, compute, message):
    pointer_before = db.execute("SELECT run_id FROM ml_current WHERE kind = %s", (kind,)).fetchone()
    with pytest.raises(PermanentError, match=message):
        ml.run(args(kinds=kind), kinds=fakes(**{kind: compute}))
    assert db.execute("SELECT run_id FROM ml_current WHERE kind = %s", (kind,)).fetchone() == pointer_before


def test_a_spark_failure_does_not_mark_the_batch_succeeded(db, monkeypatch):
    def no_spark(**kw):
        raise RuntimeError("cannot start spark")

    monkeypatch.setattr("smarthelix_ml.session.get_spark", no_spark)
    batches = [r[0] for r in db.execute("SELECT id FROM ml_batches")]
    with pytest.raises(RuntimeError):
        ml.run(args(), kinds=fakes())
    status = db.execute("SELECT status FROM ml_batches WHERE id <> ALL(%s)", (batches,)).fetchone()[0]
    assert status == "failed"


def test_an_unknown_kind_is_permanent(db):
    with pytest.raises(PermanentError, match="unknown kind"):
        ml.run(args(kinds="nonsense"), kinds=fakes())


def test_a_held_ml_lock_makes_the_job_retryable(db):
    from pipeline.constants import K_ML

    holder = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    holder.execute("SELECT pg_advisory_lock(%s)", (K_ML,))
    try:
        before = snapshot(db)
        with pytest.raises(RetryableError):
            ml.run(args(), kinds=fakes())
        assert snapshot(db) == before
    finally:
        holder.close()


# ---- a batch the worker's sweep queued (--batch-id, rule 11) ----

def queued_batch(db):
    version = db.execute("SELECT data_version FROM pipeline_state").fetchone()[0]
    return db.execute("INSERT INTO ml_batches (data_version, status) VALUES (%s, 'queued') RETURNING id",
                      (version,)).fetchone()[0]


def batch(db, batch_id):
    return db.execute("SELECT status, attempts, finished_at IS NOT NULL FROM ml_batches WHERE id = %s",
                      (batch_id,)).fetchone()


def test_a_sweep_batch_is_claimed_counted_and_closed_on_success(db):
    bid = queued_batch(db)
    before = snapshot(db)
    ml.run(args(batch_id=bid), kinds=fakes())
    assert batch(db, bid) == ("succeeded", 1, True)
    assert {r[2] for r in new_runs(db, before)} == {bid}, "every run belongs to the sweep's batch"


def test_a_retryable_failure_puts_the_sweep_batch_back_in_the_queue(db):
    def boom(profiles, params):
        raise RuntimeError("spark exploded")

    bid = queued_batch(db)
    with pytest.raises(RetryableError):
        ml.run(args(batch_id=bid), kinds=fakes(clustering=boom))
    assert batch(db, bid) == ("queued", 1, False), "still the one active batch while BullMQ retries"
    ml.run(args(batch_id=bid, force=False), kinds=fakes())  # BullMQ's retry of the same job
    assert batch(db, bid) == ("succeeded", 2, True)


def test_a_permanent_failure_closes_the_sweep_batch(db):
    def empty_vocab(profiles, params):
        raise ValueError("empty vocabulary")

    bid = queued_batch(db)
    with pytest.raises(PermanentError):
        ml.run(args(batch_id=bid, kinds="clustering"), kinds=fakes(clustering=empty_vocab))
    assert batch(db, bid) == ("failed", 1, True)


def test_a_sweep_batch_that_fails_before_it_is_claimed_is_still_closed(db):
    bid = queued_batch(db)
    with pytest.raises(PermanentError, match="unknown kind"):
        ml.run(args(batch_id=bid, kinds="nonsense"), kinds=fakes())
    assert batch(db, bid)[0] == "failed", "a queued batch left behind would block every ML run"


def test_a_closed_batch_cannot_be_claimed(db):
    bid = queued_batch(db)
    db.execute("UPDATE ml_batches SET status = 'failed', finished_at = now() WHERE id = %s", (bid,))
    before = snapshot(db)
    with pytest.raises(PermanentError, match="already closed"):
        ml.run(args(batch_id=bid), kinds=fakes())
    assert snapshot(db) == before


def test_a_sweep_batch_with_nothing_left_to_do_is_closed_as_succeeded(db):
    ml.run(args(), kinds=fakes())  # every kind is fresh after this
    bid = queued_batch(db)
    before = snapshot(db)
    ml.run(args(batch_id=bid, force=False), kinds=fakes())
    assert batch(db, bid) == ("succeeded", 1, True) and snapshot(db) == before


def test_profiles_removed_by_an_import_during_the_run_do_not_fail_clustering(db):
    """ETL may merge or delete profiles while Spark runs; the run is judged on what it loaded."""
    removed = {}

    def clustering_while_an_import_runs(profiles, params):
        ids = [r["id"] for r in profiles.select("id").collect()]
        removed["id"] = ids[0]
        db.execute("UPDATE profiles SET deleted_at = now() WHERE id = %s", (ids[0],))  # the import, meanwhile
        rows = [(pid, i % 2, "design · branding" if i % 2 == 0 else "software · it") for i, pid in enumerate(ids)]
        return profiles.sparkSession.createDataFrame(rows, "profile_id string, cluster_id int, label string"), {"k": 2}

    try:
        before = snapshot(db)
        ml.run(args(kinds="clustering"), kinds=fakes(clustering=clustering_while_an_import_runs))
        assert [(k, s) for k, s, *_ in new_runs(db, before)] == [("clustering", "succeeded")]
    finally:
        if "id" in removed:
            db.execute("UPDATE profiles SET deleted_at = NULL WHERE id = %s", (removed["id"],))
