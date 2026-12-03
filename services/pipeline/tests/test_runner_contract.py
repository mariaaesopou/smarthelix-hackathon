"""The runner's contract with the Node worker, tested without a database or Spark.

The worker reads the exit code as the verdict (0 ok, 75 retry, 65 permanent) and the last
stderr line as a retry hint, and POST /sync accepts the sources listed in
packages/shared/constants.json. If the two sides drift, jobs fail in ways nothing else shows.
"""

import json
from pathlib import Path

import pytest

from pipeline import errors
from pipeline.cli import JOBS, main
from pipeline.connectors.http import SourceUnavailable
from pipeline.etl.run import RunAlreadyActive
from pipeline.jobs import etl

CONSTANTS = json.loads(
    (Path(__file__).resolve().parents[3] / "packages" / "shared" / "constants.json").read_text(encoding="utf-8"))


def test_exit_codes_match_the_shared_constants():
    codes = CONSTANTS["exitCodes"]
    assert (errors.EXIT_OK, errors.EXIT_PERMANENT, errors.EXIT_RETRYABLE) == (
        codes["success"], codes["permanent"], codes["retryable"])


def test_every_source_the_api_accepts_has_a_connector_and_the_reverse():
    assert sorted(etl.CONNECTORS) == sorted(CONSTANTS["syncSources"])


def test_the_ml_kinds_the_sweep_checks_are_the_ones_the_ml_job_runs():
    # The worker's sweep decides "dirty" from this list; a kind missing there would never rerun.
    from pipeline.spark_jobs.kinds import default_kinds

    assert [k.name for k in default_kinds()] == CONSTANTS["mlKinds"]


def test_every_queue_job_the_worker_starts_is_a_known_job():
    # The worker launches `python -m pipeline <job>` for these; an unknown name exits 65.
    assert {"etl", "ml"} <= set(JOBS)


@pytest.fixture
def fake_etl(monkeypatch):
    """Replace the database and the run so the `etl` job can be driven by exceptions only."""
    class Conn:
        closed = False

        def close(self):
            Conn.closed = True

    monkeypatch.setattr(etl, "connect", Conn)
    monkeypatch.setenv("ERASURE_HMAC_SECRET", "x")

    def failing_with(exc):
        def run_etl(*_args, **_kwargs):
            raise exc
        monkeypatch.setattr(etl, "run_etl", run_etl)
        return Conn
    return failing_with


def test_another_active_run_is_retryable_and_the_connection_is_closed(fake_etl, capsys):
    conn = fake_etl(RunAlreadyActive("source_a"))
    assert main(["etl", "--source", "source_a"]) == errors.EXIT_RETRYABLE
    assert "another source_a run is queued or running" in capsys.readouterr().err
    assert conn.closed


def test_a_source_that_is_down_retries_and_passes_on_its_retry_after_as_the_last_line(fake_etl, capsys):
    fake_etl(SourceUnavailable("source_b answered 503", retry_after_s=12.5))
    assert main(["etl", "--source", "source_b"]) == errors.EXIT_RETRYABLE
    lines = capsys.readouterr().err.strip().splitlines()
    assert lines[-1] == "retry-after-ms: 12500", "the launcher keeps only the tail of stderr"


def test_a_source_that_is_down_without_a_hint_prints_no_retry_after(fake_etl, capsys):
    fake_etl(SourceUnavailable("source_b unreachable"))
    assert main(["etl", "--source", "source_b"]) == errors.EXIT_RETRYABLE
    assert "retry-after-ms" not in capsys.readouterr().err


def test_an_unexpected_error_in_the_job_retries_rather_than_failing_for_good(fake_etl, capsys):
    fake_etl(ZeroDivisionError("bug"))
    assert main(["etl", "--source", "source_a"]) == errors.EXIT_RETRYABLE
    assert "ZeroDivisionError" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["etl"],                                                       # --source is required
    ["etl", "--source", "source_z"],                               # not a connector
    ["etl", "--source", "source_a", "--mode", "sideways"],
    ["etl", "--source", "source_a", "--sync-run-id", "not-a-uuid"],
    [],                                                            # no job at all
])
def test_a_bad_command_line_is_permanent(argv, capsys):
    assert main(argv) == errors.EXIT_PERMANENT


def test_help_is_not_a_failure(capsys):
    assert main(["etl", "--help"]) == errors.EXIT_OK
