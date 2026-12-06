import type {
  Analytics, AnalyticsCount, Cluster, Profile, ProfileCard, Recommendation,
} from "@smarthelix/shared/generated";
import type pg from "pg";
import type {
  ProfileLookup, ProfileRepository, RecommendationKind, RecommendationLookup, SearchFilters, SearchResult,
} from "./profiles.ts";
import { byCountThenValue } from "./profiles.ts";

/** The ProfileCard columns of profile `p`; shared by search and recommendations. */
const CARD_COLUMNS = `
  p.id, p.type, p.name, p.description, p.sector, p.region, p.skills,
  ARRAY(SELECT DISTINCT sr.source
        FROM profile_sources ps
        JOIN source_records sr ON sr.id = ps.source_record_id
        WHERE ps.profile_id = p.id AND sr.deleted_at IS NULL
        ORDER BY 1) AS sources`;

/**
 * Filters shared by the page query and the count query. Every value is a bound
 * parameter: $1 q, $2 type, $3 sectors, $4 regions, $5 skill, $6 sources, $7 clusters.
 * A NULL parameter switches its filter off; the lists ($3, $4, $6, $7) match any value.
 * Clusters are read from the current clustering run only (rule 17).
 *
 * Text match (architecture rule 24): the full-text column, or a name that is
 * similar enough (pg_trgm's <% operator) so small typos in names still match.
 */
const WHERE = `
  p.deleted_at IS NULL AND p.merged_into IS NULL
  AND ($1::text IS NULL
       OR p.search @@ public.f_tsq($1)
       OR public.f_norm($1) <% public.f_norm(p.name))
  AND ($2::text IS NULL OR p.type = $2)
  AND ($3::text[] IS NULL OR p.sector = ANY($3::text[]))
  AND ($4::text[] IS NULL OR p.region = ANY($4::text[]))
  AND ($5::text IS NULL OR p.skills @> ARRAY[$5::text])
  AND ($6::text[] IS NULL OR EXISTS (
        SELECT 1 FROM profile_sources ps
        JOIN source_records sr ON sr.id = ps.source_record_id
        WHERE ps.profile_id = p.id AND sr.source = ANY($6::text[]) AND sr.deleted_at IS NULL))
  AND ($7::int[] IS NULL OR EXISTS (
        SELECT 1 FROM ml_current mc
        JOIN cluster_assignments ca ON ca.run_id = mc.run_id
        WHERE mc.kind = 'clustering' AND ca.profile_id = p.id AND ca.cluster_id = ANY($7::int[])))`;

/**
 * How complete a profile is, 0 to 6: one point each for a description of at least
 * 8 words, skills, services, a website, a sector and a region. Browsing without q
 * shows the fuller profiles first, so the first page is not the live sources' bare
 * entries in alphabetical order. Keep in step with completeness() in fixtureProfiles.ts.
 */
export const COMPLETENESS_SQL = `(
    (coalesce(array_length(regexp_split_to_array(btrim(p.description), '[[:space:]]+'), 1), 0) >= 8)::int
  + (cardinality(p.skills) > 0)::int
  + (cardinality(p.services) > 0)::int
  + (p.website IS NOT NULL)::int
  + (p.sector IS NOT NULL)::int
  + (p.region IS NOT NULL)::int)`;

/**
 * Rank (rule 24): 0.7 full-text rank + 0.3 name similarity. Without q: the most
 * complete profiles first, then by name. Thin profiles are only lower, never hidden.
 */
const PAGE_SQL = `
  SELECT ${CARD_COLUMNS}
  FROM profiles p
  WHERE ${WHERE}
  ORDER BY
    CASE WHEN $1::text IS NULL THEN NULL ELSE
      0.7 * coalesce(ts_rank_cd(p.search, public.f_tsq($1), 1 | 32), 0)
      + 0.3 * word_similarity(public.f_norm($1), public.f_norm(p.name))
    END DESC NULLS LAST,
    CASE WHEN $1::text IS NULL THEN ${COMPLETENESS_SQL} END DESC NULLS LAST,
    CASE WHEN $1::text IS NULL THEN p.name END,
    p.id
  LIMIT $8 OFFSET $9`;

const COUNT_SQL = `SELECT count(*)::int AS total FROM profiles p WHERE ${WHERE}`;

/** Clusters of the current clustering run, counting live profiles only. */
const CLUSTERS_SQL = `
  SELECT ca.cluster_id AS id, min(ca.label) AS label, count(*)::int AS size
  FROM ml_current mc
  JOIN cluster_assignments ca ON ca.run_id = mc.run_id
  JOIN profiles p ON p.id = ca.profile_id
  WHERE mc.kind = 'clustering' AND p.deleted_at IS NULL AND p.merged_into IS NULL
  GROUP BY ca.cluster_id
  ORDER BY ca.cluster_id`;

/**
 * GET /analytics in one statement, so the total and every list come from the same moment.
 * Live profiles only. A profile merged from two sources counts once in each source.
 * Rows: (field, value, count), plus one ('total', NULL, n) row.
 */
const ANALYTICS_SQL = `
  WITH live AS (
    SELECT id, type, sector, region FROM profiles
    WHERE deleted_at IS NULL AND merged_into IS NULL
  )
  SELECT 'total' AS field, NULL AS value, count(*)::int AS count FROM live
  UNION ALL
  SELECT 'source', sr.source, count(DISTINCT l.id)::int
  FROM live l
  JOIN profile_sources ps ON ps.profile_id = l.id
  JOIN source_records sr ON sr.id = ps.source_record_id AND sr.deleted_at IS NULL
  GROUP BY sr.source
  UNION ALL
  SELECT 'type', type, count(*)::int FROM live GROUP BY type
  UNION ALL
  SELECT 'sector', sector, count(*)::int FROM live GROUP BY sector
  UNION ALL
  SELECT 'region', region, count(*)::int FROM live GROUP BY region`;

const PROFILE_SQL = `
  SELECT p.id, p.type, p.name, p.description, p.sector, p.region, p.skills, p.services,
         p.needs, p.languages, p.website, p.updated_at, p.deleted_at, p.merged_into,
         coalesce((
           SELECT json_agg(json_build_object('name', s.name, 'url', s.base_url,
                                             'original_url', sr.original_url)
                           ORDER BY s.name, sr.original_url)
           FROM profile_sources ps
           JOIN source_records sr ON sr.id = ps.source_record_id
           JOIN sources s ON s.name = sr.source
           WHERE ps.profile_id = p.id AND sr.deleted_at IS NULL), '[]') AS sources,
         (SELECT json_build_object('id', ca.cluster_id, 'label', ca.label)
          FROM ml_current mc
          JOIN cluster_assignments ca ON ca.run_id = mc.run_id
          WHERE mc.kind = 'clustering' AND ca.profile_id = p.id) AS cluster
  FROM profiles p
  WHERE p.id = $1`;

/**
 * Recommendations of profile $1 from the current run of one ML kind, limited to $2.
 * Rule 21: a merged target becomes its survivor (merged_into is flattened, rule 6),
 * each target keeps its best rank, deleted targets and the profile itself are
 * dropped, and ranks are renumbered from 1. Only the run in ml_current is read,
 * so a half-written run is never visible (rule 17).
 */
function recommendationSql(table: string, targetColumn: string, matchedNeeds: string, inferredFrom: string): string {
  return `
  WITH rows AS (
    SELECT coalesce(t.merged_into, t.id) AS target_id, m.rank, m.score, ${matchedNeeds} AS matched_needs,
           ${inferredFrom} AS inferred_from
    FROM ml_current mc
    JOIN ${table} m ON m.run_id = mc.run_id
    JOIN profiles t ON t.id = m.${targetColumn}
    WHERE mc.kind = $3 AND m.profile_id = $1
  ),
  best AS (
    SELECT DISTINCT ON (target_id) target_id, rank, score, matched_needs, inferred_from
    FROM rows
    ORDER BY target_id, rank
  )
  SELECT json_build_object(${CARD_JSON}) AS profile,
         row_number() OVER (ORDER BY b.rank, p.id)::int AS rank,
         b.score, b.matched_needs, b.inferred_from
  FROM best b
  JOIN profiles p ON p.id = b.target_id
  WHERE p.deleted_at IS NULL AND p.merged_into IS NULL AND p.id <> $1
  ORDER BY b.rank, p.id
  LIMIT $2`;
}

/**
 * Clients of profile $1: the profiles whose potential partners (current matching run)
 * include $1, limited to $2. The same pairs as /partners, read from the other side.
 * - Rows pointing at a profile merged into $1 count as $1's, since a merge can come after
 *   the ML run. The id list keeps the partner_id index usable (an OR or a coalesce would not).
 * - A client that was merged becomes its survivor and keeps its best row; deleted clients
 *   and $1 itself are dropped (rule 21, as for the other lists).
 * - Each client ranked its own partners, so ranks from different lists say nothing about
 *   each other. Scores are all 0 to 1 from the same formula, so clients go best score
 *   first and are numbered from 1.
 */
function clientsSql(matchedNeeds: string, inferredFrom: string): string {
  return `
  WITH rows AS (
    SELECT coalesce(c.merged_into, c.id) AS client_id, m.score, ${matchedNeeds} AS matched_needs,
           ${inferredFrom} AS inferred_from
    FROM ml_current mc
    JOIN potential_partners m ON m.run_id = mc.run_id
    JOIN profiles c ON c.id = m.profile_id
    WHERE mc.kind = $3
      AND m.partner_id = ANY(ARRAY(SELECT $1::uuid UNION ALL SELECT id FROM profiles WHERE merged_into = $1))
  ),
  best AS (
    SELECT DISTINCT ON (client_id) client_id, score, matched_needs, inferred_from
    FROM rows
    ORDER BY client_id, score DESC
  )
  SELECT json_build_object(${CARD_JSON}) AS profile,
         row_number() OVER (ORDER BY b.score DESC, p.id)::int AS rank,
         b.score, b.matched_needs, b.inferred_from
  FROM best b
  JOIN profiles p ON p.id = b.client_id
  WHERE p.deleted_at IS NULL AND p.merged_into IS NULL AND p.id <> $1
  ORDER BY b.score DESC, p.id
  LIMIT $2`;
}

// reasons holds {"matched_needs": [...], "inferred_from": [...]} (potential-partner.json);
// a missing matched_needs means none, a missing inferred_from means the needs are stated.
const MATCHED_NEEDS = "ARRAY(SELECT jsonb_array_elements_text(coalesce(m.reasons -> 'matched_needs', '[]')))";
const INFERRED_FROM = "ARRAY(SELECT jsonb_array_elements_text(coalesce(m.reasons -> 'inferred_from', '[]')))";

/** CARD_COLUMNS as a JSON object, for the nested profile of a recommendation. */
const CARD_JSON = `
  'id', p.id, 'type', p.type, 'name', p.name, 'description', p.description,
  'sector', p.sector, 'region', p.region, 'skills', p.skills,
  'sources', ARRAY(SELECT DISTINCT sr.source
                   FROM profile_sources ps
                   JOIN source_records sr ON sr.id = ps.source_record_id
                   WHERE ps.profile_id = p.id AND sr.deleted_at IS NULL
                   ORDER BY 1)`;

const RECOMMENDATION_SQL: Record<RecommendationKind, { sql: string; mlKind: string }> = {
  similar: {
    sql: recommendationSql("similar_profiles", "similar_id", "ARRAY[]::text[]", "ARRAY[]::text[]"),
    mlKind: "similarity",
  },
  partners: {
    sql: recommendationSql("potential_partners", "partner_id", MATCHED_NEEDS, INFERRED_FROM),
    mlKind: "matching",
  },
  clients: {
    sql: clientsSql(MATCHED_NEEDS, INFERRED_FROM),
    mlKind: "matching",
  },
};

const STATE_SQL = "SELECT deleted_at, merged_into FROM profiles WHERE id = $1";

type ProfileRow = Profile & { deleted_at: Date | null; merged_into: string | null; updated_at: Date };

/** A pool, or one client inside a transaction (the tests roll theirs back). */
export type Queryable = Pick<pg.Pool, "query">;

/** Reads profiles from PostgreSQL with parameterised SQL (no ORM: the search is in SQL functions). */
export function createDbProfileRepository(pool: Queryable): ProfileRepository {
  return {
    async search(f: SearchFilters): Promise<SearchResult> {
      const list = (values?: string[]) => (values?.length ? values : null);
      const filters = [f.q ?? null, f.type ?? null, list(f.sector), list(f.region),
                       f.skill ?? null, list(f.source), f.cluster?.length ? f.cluster : null];
      const [page, count] = await Promise.all([
        pool.query<ProfileCard>(PAGE_SQL, [...filters, f.limit, f.offset]),
        pool.query<{ total: number }>(COUNT_SQL, filters),
      ]);
      return { items: page.rows, total: count.rows[0].total };
    },

    async clusters(): Promise<Cluster[]> {
      const { rows } = await pool.query<Cluster>(CLUSTERS_SQL);
      return rows;
    },

    async analytics(): Promise<Analytics> {
      const { rows } = await pool.query<{ field: string; value: string | null; count: number }>(ANALYTICS_SQL);
      const list = (field: string): AnalyticsCount[] =>
        rows.filter((r) => r.field === field).map(({ value, count }) => ({ value, count })).sort(byCountThenValue);
      return {
        total: rows.find((r) => r.field === "total")?.count ?? 0,
        by_source: list("source"),
        by_type: list("type"),
        by_sector: list("sector"),
        by_region: list("region"),
      };
    },

    async findById(id: string): Promise<ProfileLookup> {
      const { rows } = await pool.query<ProfileRow>(PROFILE_SQL, [id]);
      const row = rows[0];
      if (!row || row.deleted_at) return { kind: "missing" };
      // merged_into is flattened on every merge (rule 6), so it is the survivor.
      if (row.merged_into) return { kind: "merged", survivorId: row.merged_into };
      const { deleted_at: _deleted, merged_into: _merged, ...profile } = row;
      return { kind: "found", profile: { ...profile, updated_at: row.updated_at.toISOString() } };
    },

    async recommendations(id: string, kind: RecommendationKind, limit: number): Promise<RecommendationLookup> {
      const { rows: [state] } = await pool.query<{ deleted_at: Date | null; merged_into: string | null }>(
        STATE_SQL, [id]);
      if (!state || state.deleted_at) return { kind: "missing" };
      if (state.merged_into) return { kind: "merged", survivorId: state.merged_into };
      const { sql, mlKind } = RECOMMENDATION_SQL[kind];
      const { rows } = await pool.query<Recommendation>(sql, [id, limit, mlKind]);
      return { kind: "found", items: rows };
    },
  };
}
