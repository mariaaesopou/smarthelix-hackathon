"""`python -m pipeline ml`: one batch that runs similarity, matching and clustering.

    1. take the ML locks, close runs a dead process left behind
    2. read data_version, then skip every kind whose current run is already that fresh
    3. start Spark once and load the live profiles once, for all remaining kinds
    4. per kind: start a run, compute, write over JDBC, validate, switch ml_current
    5. close the batch

Each kind has its own run, so a failure never takes the others down (rule 17): the kinds that
succeeded stay committed, and the job exits 75 so BullMQ retries. The retry finds those kinds
fresh and redoes only the failed ones. A job whose failed kinds all failed permanently exits 65.

Every run is stamped with the data_version read in step 2, before the profiles were loaded: if
the data changes during the job, the runs look stale and the next batch recomputes them.

Who owns the batch: run by hand (no --batch-id), the job opens its own batch and closes it. Started
by the worker's sweep (--batch-id, rule 11), the batch already exists as 'queued': the job marks it
'running' and counts the attempt, then closes it on success or on a permanent failure, and puts it
back to 'queued' on a retryable one, so it stays the one active batch while BullMQ retries.
"""

import argparse
import os
import sys
import time
import uuid

from ..db import connect, database_url
from ..errors import PermanentError, RetryableError
from .jdbc import write_jdbc
from .kinds import Kind, default_kinds
from .ml_run import (acquire_run_locks, claim_batch, close_batch, fail_run, finish_run, is_fresh, open_batch,
                     prune_old_runs, release_run_locks, settle_batch, start_run)


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--batch-id", type=uuid.UUID, default=None,
                   help="ml_batches id to attach to; omit to create (and close) a batch for this job")
    p.add_argument("--kinds", default=None, help="comma-separated subset to run (default: all)")
    p.add_argument("--force", action="store_true", help="recompute kinds even when their results are fresh")
    p.add_argument("--k", type=int, default=20, help="neighbours / partners stored per profile")


def _select(registry: list[Kind], wanted: str | None) -> list[Kind]:
    if not wanted:
        return registry
    names = [n.strip() for n in wanted.split(",") if n.strip()]
    unknown = sorted(set(names) - {k.name for k in registry})
    if unknown:
        raise PermanentError(f"unknown kind(s) {unknown}; choose from {[k.name for k in registry]}")
    return [k for k in registry if k.name in names]


def _run_kind(conn, profiles, kind: Kind, batch_id, data_version: int, loaded: int) -> dict:
    from pyspark.sql import functions as F

    current = start_run(conn, kind.name, batch_id, kind.params, data_version=data_version)
    started = time.perf_counter()
    try:
        frame, extra = kind.compute(profiles, kind.params)
        write_jdbc(frame.withColumn("run_id", F.lit(str(current.id))), kind.table)
        # The validators judge the rows against the snapshot this run used, not today's data.
        metrics = extra | kind.validate(conn, current, kind.params, extra | {"profiles_loaded": loaded})
        metrics["seconds"] = round(time.perf_counter() - started, 1)
        finish_run(conn, current, metrics)
    except ValueError as exc:
        # e.g. "empty vocabulary": too little data. Retrying cannot add data.
        fail_run(conn, current, kind.table, str(exc))
        raise PermanentError(str(exc)) from exc
    except Exception as exc:
        fail_run(conn, current, kind.table, str(exc))
        raise
    metrics["pruned_runs"] = prune_old_runs(conn, kind.name)
    return metrics


def run(args: argparse.Namespace, kinds: list[Kind] | None = None) -> None:
    try:
        _run(args, kinds)
    except PermanentError:
        # A sweep batch must never stay queued after a permanent failure, wherever it happened
        # (an unknown kind fails before the batch is even claimed): it would block every ML run.
        if args.batch_id is not None:
            _close_failed(args.batch_id)
        raise


def _close_failed(batch_id) -> None:
    try:
        conn = connect()
    except Exception:  # noqa: BLE001 - the sweep closes it later
        return
    try:
        settle_batch(conn, batch_id, "failed")
    finally:
        conn.close()


def _run(args: argparse.Namespace, kinds: list[Kind] | None) -> None:
    registry = kinds if kinds is not None else default_kinds(args.k)
    selected = _select(registry, args.kinds)
    conn = connect()
    try:
        reaped = acquire_run_locks(conn, args.batch_id)
        if reaped:
            print(f"closed {reaped} run(s) left running by a dead process", file=sys.stderr, flush=True)
        owns_batch = args.batch_id is None
        if not owns_batch:
            claim_batch(conn, args.batch_id)
        data_version = conn.execute("SELECT data_version FROM pipeline_state").fetchone()[0]
        todo = [k for k in selected if args.force or not is_fresh(conn, k.name, data_version)]
        if not todo:
            print(f"ml up to date at data_version {data_version}: nothing to do", flush=True)
            if not owns_batch:
                settle_batch(conn, args.batch_id, "succeeded")
            release_run_locks(conn)
            conn.close()
            return
        batch_id = open_batch(conn, data_version) if owns_batch else args.batch_id
    except BaseException:
        conn.close()  # also releases any lock taken
        raise

    failures: dict[str, Exception] = {}
    finished = False  # False if Spark itself failed to start or load: the batch is then not a success
    spark = None
    try:
        from smarthelix_ml.db import load_profiles_jdbc
        from smarthelix_ml.session import get_spark

        spark = get_spark(app_name="ml", driver_memory=os.environ.get("SPARK_DRIVER_MEMORY", "2g"), jdbc=True)
        profiles = load_profiles_jdbc(spark, database_url()).cache()
        loaded = profiles.count()  # materialise now: every kind sees the same snapshot
        for kind in todo:
            try:
                metrics = _run_kind(conn, profiles, kind, batch_id, data_version, loaded)
                print(f"{kind.name} ok: {metrics}", flush=True)
            except Exception as exc:  # noqa: BLE001 - recorded, reported at the end
                failures[kind.name] = exc
                print(f"{kind.name} failed: {exc}", file=sys.stderr, flush=True)
        finished = True
    finally:
        if spark is not None:
            spark.stop()
        if owns_batch:
            close_batch(conn, batch_id, ok=finished and not failures)
        else:
            permanent = finished and failures and all(isinstance(e, PermanentError) for e in failures.values())
            settle_batch(conn, batch_id,
                         "succeeded" if finished and not failures else "failed" if permanent else "queued")
        release_run_locks(conn)
        conn.close()

    if failures:
        summary = "; ".join(f"{name}: {exc}" for name, exc in failures.items())
        if all(isinstance(exc, PermanentError) for exc in failures.values()):
            raise PermanentError(f"ml kinds failed permanently: {summary}")
        raise RetryableError(f"ml kinds failed: {summary}")
