"""Resolution: one source record makes one profile (rule 4), then cross-source dedup (rule 5).

The input is records whose resolved_hash differs from their hash. Each new record gets its own
profile; every profile touched by a changed record is rebuilt from all of its records (so a
change in one source never wipes what another source contributed); finally profiles of the same
business from different sources are merged (resolution/dedup.py).
"""

from dataclasses import dataclass

from psycopg import Connection

from pipeline.constants import K_ERASURE
from pipeline.resolution.dedup import merge_duplicates, rebuild_profile

PENDING_SQL = """
SELECT sr.id, sr.raw, sr.source_updated_at, ps.profile_id
FROM source_records sr
LEFT JOIN profile_sources ps ON ps.source_record_id = sr.id
WHERE sr.deleted_at IS NULL AND sr.resolved_hash IS DISTINCT FROM sr.hash
ORDER BY sr.id
FOR UPDATE OF sr
"""

FIELDS = ("type", "name", "description", "sector", "region", "skills", "services",
          "needs", "languages", "website")

INSERT_SQL = f"""
INSERT INTO profiles ({", ".join(FIELDS)}, updated_at)
VALUES ({", ".join(f"%({f})s" for f in FIELDS)}, coalesce(%(updated_at)s, now()))
RETURNING id
"""


@dataclass
class ResolutionResult:
    created: int = 0
    updated: int = 0
    merged: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.created or self.updated or self.merged)


def resolve(conn: Connection) -> ResolutionResult:
    """Build or refresh the profile of every changed record, in one transaction.

    When anything changed, data_version goes up in the same transaction (rule 10),
    which later tells the ML debounce that the Spark results are stale.
    """
    result = ResolutionResult()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (K_ERASURE,))
        touched = []
        for record_id, raw, updated_at, profile_id in conn.execute(PENDING_SQL).fetchall():
            values = {f: raw[f] for f in FIELDS} | {"updated_at": updated_at}
            if profile_id:
                touched.append(profile_id)
                result.updated += 1
            else:
                (new_id,) = conn.execute(INSERT_SQL, values).fetchone()
                conn.execute(
                    "INSERT INTO profile_sources (source_record_id, profile_id, match_method, confidence)"
                    " VALUES (%s, %s, 'new', 1)", (record_id, new_id))
                result.created += 1
            conn.execute("UPDATE source_records SET resolved_hash = hash WHERE id = %s", (record_id,))
        for profile_id in dict.fromkeys(touched):
            rebuild_profile(conn, profile_id)
        result.merged = merge_duplicates(conn)
        if result.changed:
            conn.execute(
                "UPDATE pipeline_state SET data_version = data_version + 1, last_change_at = now(),"
                " dirty_since = coalesce(dirty_since, now())")
    return result
