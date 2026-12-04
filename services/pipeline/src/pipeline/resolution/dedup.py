"""Cross-source deduplication: one profile per real-world business, built from every source.

Rule (decided on day 7, see docs/architecture.md rule 5): two live profiles are the same
business when their normalised name and their region are equal and their records come from
different sources. Type is NOT compared, because each connector produces its own types
(source A: sme and young_entrepreneur, source B: freelancer), so a same-type rule could never
match across them.

    merge      the losing profile gets merged_into = survivor; its source records move to the
               survivor ('name_region', confidence 0.8, or 0.9 when the websites share a domain)
    survivor   the business type wins (sme, then young_entrepreneur, then freelancer), then the
               profile with more sources, then the smaller id, so the choice is stable
    flatten    every profile that pointed at the loser now points at the survivor (rule 6)
    rebuild    the survivor is rebuilt from all its records, see rebuild_profile
    unmerge    never automatic: a record that later changes its name does not split a profile

Seeded databases store raw = '{}' for every record (the seed has no source data), so a profile
that was never synced has no usable raw. Before such a profile is merged its own values are
written back into its records' raw (backfill_raw): they are all the data that profile has.

Two profiles that share a source are never merged (a source's own records are authoritative, so
two A records with the same name are two businesses), and neither are profiles without a region.
A one-word name ("Sotiris", "Nik") is not enough on its own: live sources such as Freelancer.com
show many people by first name only, so a one-word pair merges only when both have a website on
the same domain.
Only merged_into is set, never a delete, so a merge can be undone by hand (the API answers 307).
"""

from datetime import datetime, timezone
from urllib.parse import urlparse

from psycopg import Connection

# Plain, lowercase, accent-free words only: punctuation and spacing differences do not matter.
# Dots go first, so a company form matches however it is written (ΑΕ = Α.Ε., SA = S.A.).
NAME_KEY_SQL = ("btrim(regexp_replace(regexp_replace(public.f_norm(p.name), '[.]', '', 'g'),"
                " '[^[:alnum:]]+', ' ', 'g'))")

TYPE_RANK = {"sme": 0, "young_entrepreneur": 1, "freelancer": 2}
SCALARS = ("type", "name", "description", "sector", "region", "website")
LISTS = ("skills", "services", "needs", "languages")
REQUIRED_RAW = (*SCALARS, *LISTS)
CONFIDENCE_NAME_REGION = 0.8
CONFIDENCE_NAME_REGION_DOMAIN = 0.9

# Websites that belong to a platform, not to the business, say nothing about identity.
SHARED_DOMAINS = {"facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com",
                  "tiktok.com", "google.com", "wixsite.com", "business.site", "linktr.ee", "github.io"}

CANDIDATES_SQL = f"""
SELECT p.id, {NAME_KEY_SQL} AS name_key, p.region, p.type, p.website,
       array_agg(DISTINCT sr.source) AS sources
FROM profiles p
JOIN profile_sources ps ON ps.profile_id = p.id
JOIN source_records sr ON sr.id = ps.source_record_id AND sr.deleted_at IS NULL
WHERE p.deleted_at IS NULL AND p.merged_into IS NULL AND p.region IS NOT NULL
GROUP BY p.id
"""


def registered_domain(website: str | None) -> str | None:
    """'https://www.shop.example.gr/x' -> 'shop.example.gr'; None for a missing or shared host."""
    if not website:
        return None
    host = (urlparse(website if "//" in website else f"//{website}").hostname or "").lower()
    host = host.removeprefix("www.")
    if not host or any(host == d or host.endswith("." + d) for d in SHARED_DOMAINS):
        return None
    return host


def backfill_raw(conn: Connection, profile_id) -> None:
    """Give records that carry no source data (a seed's raw = '{}') the profile's current values.

    Only meaningful before a merge, while the profile still holds just what that record gave it.
    """
    conn.execute(
        "UPDATE source_records sr SET raw = jsonb_build_object("
        " 'type', p.type, 'name', p.name, 'description', p.description, 'sector', p.sector,"
        " 'region', p.region, 'website', p.website, 'skills', to_jsonb(p.skills),"
        " 'services', to_jsonb(p.services), 'needs', to_jsonb(p.needs), 'languages', to_jsonb(p.languages))"
        " FROM profile_sources ps JOIN profiles p ON p.id = ps.profile_id"
        " WHERE ps.source_record_id = sr.id AND ps.profile_id = %s AND NOT (sr.raw ?& %s)",
        (profile_id, list(REQUIRED_RAW)))


def rebuild_profile(conn: Connection, profile_id) -> None:
    """Set a profile's fields from all of its source records.

    The primary record (business type first, then newest) supplies the scalars, with later
    records filling gaps; lists are the order-preserving union. For a profile with one record
    this is exactly that record's values, which is what the one-to-one resolver always did.
    """
    rows = conn.execute(
        "SELECT sr.raw, sr.source_updated_at, sr.source, sr.id FROM profile_sources ps"
        " JOIN source_records sr ON sr.id = ps.source_record_id"
        " WHERE ps.profile_id = %s AND sr.deleted_at IS NULL", (profile_id,)).fetchall()
    rows = [r for r in rows if all(k in r[0] for k in REQUIRED_RAW)]  # a record with no data adds nothing
    if not rows:
        return
    epoch = datetime.fromtimestamp(0, timezone.utc)
    rows.sort(key=lambda r: (TYPE_RANK.get(r[0]["type"], 9), r[1] is None,
                             -(r[1] or epoch).timestamp(), r[2], str(r[3])))
    raws = [r[0] for r in rows]
    values: dict = {"type": raws[0]["type"], "name": raws[0]["name"]}
    for f in SCALARS[2:]:
        values[f] = next((raw[f] for raw in raws if raw[f] not in (None, "")), raws[0][f])
    for f in LISTS:
        values[f] = list(dict.fromkeys(item for raw in raws for item in raw[f]))
    stamps = [r[1] for r in rows if r[1] is not None]
    values["updated_at"] = max(stamps) if stamps else None
    values["profile_id"] = profile_id
    conn.execute(
        "UPDATE profiles SET " + ", ".join(f"{f} = %({f})s" for f in (*SCALARS, *LISTS))
        + ", updated_at = coalesce(%(updated_at)s, now()) WHERE id = %(profile_id)s", values)


def _merge(conn: Connection, survivor, loser, confidence: float) -> None:
    conn.execute("UPDATE profile_sources SET profile_id = %s, match_method = 'name_region', confidence = %s"
                 " WHERE profile_id = %s", (survivor, confidence, loser))
    conn.execute("UPDATE profiles SET merged_into = %s WHERE id = %s", (survivor, loser))
    conn.execute("UPDATE profiles SET merged_into = %s WHERE merged_into = %s", (survivor, loser))


def merge_duplicates(conn: Connection) -> int:
    """Merge every group of same-name, same-region profiles from different sources; returns merges."""
    groups: dict[tuple[str, str], list] = {}
    for pid, key, region, ptype, website, sources in conn.execute(CANDIDATES_SQL).fetchall():
        if key:
            groups.setdefault((key, region), []).append((pid, ptype, website, set(sources)))

    merges = 0
    for (key, _region), members in groups.items():
        if len(members) < 2:
            continue
        one_word = len(key.split()) < 2
        members.sort(key=lambda m: (TYPE_RANK.get(m[1], 9), -len(m[3]), str(m[0])))
        survivor = members[0]
        taken = set(survivor[3])
        changed = False
        backfilled = False
        for pid, _type, website, sources in members[1:]:
            if sources & taken:
                continue  # shares a source with the survivor: a different business of that source
            domain, survivor_domain = registered_domain(website), registered_domain(survivor[2])
            if domain is not None and survivor_domain is not None and domain != survivor_domain:
                continue  # each has its own, different website: two businesses that share a name
            same_site = domain is not None and domain == survivor_domain
            if one_word and not same_site:
                continue  # a first name alone is shared by many people: not evidence of one business
            if not backfilled:
                backfill_raw(conn, survivor[0])
                backfilled = True
            backfill_raw(conn, pid)
            _merge(conn, survivor[0], pid, CONFIDENCE_NAME_REGION_DOMAIN if same_site else CONFIDENCE_NAME_REGION)
            taken |= sources
            merges += 1
            changed = True
        if changed:
            rebuild_profile(conn, survivor[0])
    return merges
