"""The ML kinds the `ml` job can run: what each computes, where it lands, how it is checked.

Role 2 owns the compute functions (services/ml); this module only adapts them to the
run lifecycle in ml_run.py. A kind is a name (the ml_runs.kind value), the table its rows
go to, a compute function and a validator that looks at what actually landed in Postgres.

    compute(profiles, params) -> (DataFrame of the table's columns without run_id, extra metrics)
    validate(conn, run, params, extra) -> metrics dict; raises PermanentError if the rows are wrong
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from psycopg import Connection

from ..errors import PermanentError
from .ml_run import Run
from .similarity import _validate as _validate_similarity

SCORE_SLACK = 1e-4  # scores are stored as real (float32)


@dataclass(frozen=True)
class Kind:
    name: str
    table: str
    compute: Callable
    validate: Callable
    params: dict = field(default_factory=dict)


def _compute_similarity(profiles, params):
    from smarthelix_ml.similarity import compute_similar

    return compute_similar(profiles, params["k"]), {}


def _compute_matching(profiles, params):
    from smarthelix_ml.partners import compute_partners

    return compute_partners(profiles, params["k"]), {}


def _compute_clustering(profiles, params):
    from smarthelix_ml.clusters import cluster_profiles

    result = cluster_profiles(profiles)
    return result.assignments, result.metrics()


def _validate_similarity_rows(conn: Connection, run: Run, params: dict, extra: dict) -> dict:
    return _validate_similarity(conn, run, params["k"])


def _validate_matching(conn: Connection, run: Run, params: dict, extra: dict) -> dict:
    rows, profiles, deepest, low, high, empty = conn.execute(
        "SELECT count(*), count(DISTINCT profile_id), coalesce(max(rank), 0), min(score), max(score),"
        " count(*) FILTER (WHERE jsonb_typeof(reasons) <> 'object'"
        "   OR coalesce(jsonb_array_length(reasons -> 'matched_needs'), 0) = 0)"
        " FROM potential_partners WHERE run_id = %s", (run.id,)).fetchone()
    if rows == 0:
        raise PermanentError("compute_partners produced no rows")
    if deepest > params["k"]:
        raise PermanentError(f"rank {deepest} exceeds k={params['k']}")
    if low < -SCORE_SLACK or high > 1 + SCORE_SLACK:
        raise PermanentError(f"partner scores must be within 0..1, found {low:.3f}..{high:.3f}")
    if empty:
        raise PermanentError(f"{empty} partner rows explain nothing (empty matched_needs)")
    return {"rows": rows, "profiles_with_list": profiles, "k": params["k"],
            "score_min": round(low, 4), "score_max": round(high, 4)}


def _validate_clustering(conn: Connection, run: Run, params: dict, extra: dict) -> dict:
    rows, clusters, unlabelled = conn.execute(
        "SELECT count(*), count(DISTINCT cluster_id), count(*) FILTER (WHERE trim(label) = '')"
        " FROM cluster_assignments WHERE run_id = %s", (run.id,)).fetchone()
    # Compare with the profiles the job loaded, not with the live count now: an import may merge
    # or delete profiles while Spark runs (ETL never takes K_ML), and those rows are still right
    # for the snapshot this run used. The live count is only a fallback for callers without one.
    loaded = extra.get("profiles_loaded")
    if loaded is None:
        loaded = conn.execute(
            "SELECT count(*) FROM profiles WHERE deleted_at IS NULL AND merged_into IS NULL").fetchone()[0]
    if rows == 0:
        raise PermanentError("compute_clusters produced no rows")
    # Fewer rows than profiles is normal: a profile with no words has no cosine distance.
    if rows > loaded:
        raise PermanentError(f"{rows} cluster rows for {loaded} profiles loaded")
    if clusters != extra["k"]:
        raise PermanentError(f"expected {extra['k']} clusters, found {clusters}")
    if unlabelled:
        raise PermanentError(f"{unlabelled} cluster rows have an empty label")
    return {"rows": rows, "clusters": clusters, "unclustered": loaded - rows}


def default_kinds(k: int = 20) -> list[Kind]:
    """In run order. Each is independent: one failing never blocks the others (rule 17)."""
    return [
        Kind("similarity", "similar_profiles", _compute_similarity, _validate_similarity_rows, {"k": k}),
        Kind("matching", "potential_partners", _compute_matching, _validate_matching, {"k": k}),
        Kind("clustering", "cluster_assignments", _compute_clustering, _validate_clustering, {}),
    ]
