"""The ML run lifecycle in ml_run.py, one function at a time, against the Compose Postgres.

test_ml_job.py drives whole batches through the CLI and test_ml_locks.py covers the locks and
pruning; these test the lifecycle functions themselves: start_run, finish_run, fail_run,
open_batch, close_batch, is_fresh and the dead-run cleanup. (Pruning is in test_ml_locks.py:
it deletes old runs, which must never happen to a developer's real ones.) No Spark. Each test leaves the
database as found (runs, batches and the ml_current pointers are restored).
"""

import os
import uuid

import psycopg
import pytest

from pipeline.errors import PermanentError, RetryableError
from pipeline.spark_jobs.ml_run import (
    _reap_dead_runs, close_batch, fail_run, finish_run, is_fresh, open_batch, start_run,
)

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="DATABASE_URL not set")

KINDS = ("similarity", "matching", "clustering")


@pytest.fixture
def db():
    conn = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    if conn.execute("SELECT count(*) FROM ml_batches WHERE status IN ('queued', 'running')").fetchone()[0]:
        conn.close()
        pytest.skip("an ML batch is queued or running in this database")
    runs = [r[0] for r in conn.execute("SELECT id FROM ml_runs")]
    batches = [r[0] for r in conn.execute("SELECT id FROM ml_batches")]
    pointers = dict(conn.execute("SELECT kind, run_id FROM ml_current").fetchall())
    conn.execute("DELETE FROM ml_current")  # so "no current run" is a state the tests can rely on
    try:
        yield conn
    finally:
        # Put the pointers back first (the real runs are never touched by these tests), then
        # remove only what the test made. A failure in one step must not skip the others.
        try:
            conn.execute("DELETE FROM ml_current")
            for kind, run_id in pointers.items():
                conn.execute("INSERT INTO ml_current (kind, run_id) VALUES (%s, %s)", (kind, run_id))
        finally:
            conn.execute("DELETE FROM ml_runs WHERE id <> ALL(%s)", (runs,))
            conn.execute("DELETE FROM ml_batches WHERE id <> ALL(%s)", (batches,))
            conn.close()


def profile_ids(db, n=2):
    return [r[0] for r in db.execute("SELECT id FROM profiles ORDER BY id LIMIT %s", (n,))]


def run_row(db, run):
    return db.execute("SELECT status, data_version, metrics, finished_at FROM ml_runs WHERE id = %s", (run.id,)).fetchone()


def batch_status(db, batch_id):
    return db.execute("SELECT status FROM ml_batches WHERE id = %s", (batch_id,)).fetchone()[0]


def current(db, kind):
    row = db.execute("SELECT run_id FROM ml_current WHERE kind = %s", (kind,)).fetchone()
    return row[0] if row else None


def counts(db):
    return db.execute("SELECT (SELECT count(*) FROM ml_runs), (SELECT count(*) FROM ml_batches)").fetchone()


# ---- start_run ----

def test_a_run_that_makes_its_own_batch_is_stamped_with_the_current_data_version(db):
    version = db.execute("SELECT data_version FROM pipeline_state").fetchone()[0]
    run = start_run(db, "clustering", None, {"k": 3})
    assert run.owns_batch and run.kind == "clustering" and run.data_version == version
    assert run_row(db, run)[:2] == ("running", version)
    assert batch_status(db, run.batch_id) == "running"
    assert db.execute("SELECT params FROM ml_runs WHERE id = %s", (run.id,)).fetchone()[0] == {"k": 3}


def test_a_run_in_a_given_batch_uses_the_version_it_was_told_and_does_not_own_the_batch(db):
    batch = open_batch(db, 5)
    run = start_run(db, "similarity", batch, {}, data_version=5)
    assert not run.owns_batch and run.batch_id == batch and run.data_version == 5


def test_a_second_active_batch_is_retryable_and_leaves_nothing_behind(db):
    open_batch(db, 1)
    before = counts(db)
    with pytest.raises(RetryableError, match="already queued or running"):
        open_batch(db, 1)
    with pytest.raises(RetryableError, match="already queued or running"):
        start_run(db, "clustering", None, {})   # would need a second batch
    assert counts(db) == before, "a refused start must not leave a half-made batch or run"


def test_a_batch_that_does_not_exist_is_permanent(db):
    before = counts(db)
    with pytest.raises(PermanentError, match="does not exist"):
        start_run(db, "clustering", uuid.uuid4(), {})
    assert counts(db) == before


# ---- finish_run ----

def test_finishing_marks_the_run_succeeded_makes_it_current_and_closes_its_own_batch(db):
    run = start_run(db, "clustering", None, {})
    assert current(db, "clustering") is None
    finish_run(db, run, {"rows": 7})
    status, _version, metrics, finished = run_row(db, run)
    assert (status, metrics) == ("succeeded", {"rows": 7}) and finished is not None
    assert current(db, "clustering") == run.id
    assert batch_status(db, run.batch_id) == "succeeded"


def test_finishing_moves_only_its_own_kinds_pointer(db):
    first = start_run(db, "clustering", None, {})
    finish_run(db, first, {})
    other = start_run(db, "similarity", None, {})
    finish_run(db, other, {})
    assert current(db, "clustering") == first.id and current(db, "similarity") == other.id


def test_a_newer_run_replaces_the_pointer_and_the_old_one_stays_for_rollback(db):
    first = start_run(db, "clustering", None, {})
    finish_run(db, first, {})
    second = start_run(db, "clustering", None, {})
    finish_run(db, second, {})
    assert current(db, "clustering") == second.id
    assert run_row(db, first)[0] == "succeeded", "the previous run is kept as a rollback target"


def test_finishing_a_run_in_someone_elses_batch_leaves_that_batch_open(db):
    batch = open_batch(db, 2)
    run = start_run(db, "similarity", batch, {}, data_version=2)
    finish_run(db, run, {})
    assert batch_status(db, batch) == "running", "the job that opened the batch closes it"
    close_batch(db, batch, ok=True)
    assert batch_status(db, batch) == "succeeded"
    close_batch(db, batch, ok=False)    # closing again just records the last word
    assert batch_status(db, batch) == "failed"


# ---- fail_run ----

def test_failing_removes_the_partial_rows_and_keeps_the_previous_results_current(db):
    good = start_run(db, "clustering", None, {})
    finish_run(db, good, {})
    a, b = profile_ids(db)
    bad = start_run(db, "clustering", None, {})
    db.execute("INSERT INTO cluster_assignments (run_id, profile_id, cluster_id, label) VALUES (%s, %s, 0, 'x'), (%s, %s, 1, 'y')",
               (bad.id, a, bad.id, b))
    fail_run(db, bad, "cluster_assignments", "boom")
    assert db.execute("SELECT count(*) FROM cluster_assignments WHERE run_id = %s", (bad.id,)).fetchone()[0] == 0
    status, _v, metrics, finished = run_row(db, bad)
    assert status == "failed" and metrics == {"error": "boom"} and finished is not None
    assert batch_status(db, bad.batch_id) == "failed"
    assert current(db, "clustering") == good.id, "readers keep following the last complete run"


def test_a_failure_in_someone_elses_batch_does_not_close_it(db):
    batch = open_batch(db, 3)
    run = start_run(db, "similarity", batch, {}, data_version=3)
    fail_run(db, run, "similar_profiles", "boom")
    assert run_row(db, run)[0] == "failed" and batch_status(db, batch) == "running"


def test_a_long_error_is_cut_to_500_characters(db):
    run = start_run(db, "clustering", None, {})
    fail_run(db, run, "cluster_assignments", "x" * 2000)
    assert len(run_row(db, run)[2]["error"]) == 500


def test_failing_and_closing_never_raise_on_a_dead_connection(db):
    run = start_run(db, "clustering", None, {})
    dead = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    dead.close()
    fail_run(dead, run, "cluster_assignments", "boom")        # best effort: must not hide the real error
    close_batch(dead, run.batch_id, ok=False)
    assert run_row(db, run)[0] == "running", "nothing was changed, and nothing was raised"


# ---- is_fresh ----

def test_freshness_compares_the_current_runs_version_with_the_data_version(db):
    assert not is_fresh(db, "clustering", 1), "no current run yet"
    run = start_run(db, "clustering", None, {})
    assert not is_fresh(db, "clustering", 1), "a running run is not current"
    finish_run(db, run, {})
    v = run.data_version
    assert is_fresh(db, "clustering", v) and is_fresh(db, "clustering", v - 1)
    assert not is_fresh(db, "clustering", v + 1), "data changed since this run read it"
    assert not is_fresh(db, "similarity", v), "freshness is per kind"


# ---- dead-run cleanup ----

def test_a_dead_run_is_closed_with_its_partial_rows_removed(db):
    a, b = profile_ids(db)
    dead = start_run(db, "similarity", None, {})
    db.execute("INSERT INTO similar_profiles (run_id, profile_id, similar_id, rank, score) VALUES (%s, %s, %s, 1, 0.5)",
               (dead.id, a, b))
    assert _reap_dead_runs(db, None) == 1
    status, _v, metrics, _f = run_row(db, dead)
    assert status == "failed" and "process died" in metrics["error"]
    assert db.execute("SELECT count(*) FROM similar_profiles WHERE run_id = %s", (dead.id,)).fetchone()[0] == 0
    assert batch_status(db, dead.batch_id) == "failed"
    start_run(db, "similarity", None, {})   # the one-active-batch index is free again


def test_the_batch_a_job_just_opened_is_not_closed_by_the_cleanup(db):
    mine = open_batch(db, 4)
    assert _reap_dead_runs(db, mine) == 0
    assert batch_status(db, mine) == "running"


def test_cleanup_with_nothing_running_does_nothing(db):
    assert _reap_dead_runs(db, None) == 0
