import type {
  Analytics, AnalyticsCount, Cluster, Profile, ProfileCard, Recommendation,
} from "@smarthelix/shared/generated";
import data from "./fixtures/profiles.json" with { type: "json" };
import type {
  ProfileLookup, ProfileRepository, RecommendationKind, RecommendationLookup, SearchFilters, SearchResult,
} from "./profiles.ts";
import { byCountThenValue } from "./profiles.ts";

/** One hand-made ML row, in rank order: the target and its score. */
interface FixtureRow {
  id: string;
  score: number;
  matched_needs?: string[];
  /** The rules behind a guess, when the needs are not the profile's own. */
  inferred_from?: string[];
}

interface FixtureFile {
  profiles: Profile[];
  /** Merged profile id -> the profile it was merged into. */
  merged: Record<string, string>;
  /** Hand-made rows of similar_profiles and potential_partners, by subject id. */
  similar: Record<string, FixtureRow[]>;
  partners: Record<string, FixtureRow[]>;
}

/** Lower case, no Greek accents, final sigma as sigma: like f_norm in the database. */
export function normalize(text: string): string {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replaceAll("ς", "σ");
}

function toCard(p: Profile): ProfileCard {
  return {
    id: p.id,
    type: p.type,
    name: p.name,
    description: p.description,
    sector: p.sector,
    region: p.region,
    skills: p.skills,
    // A profile has at least one source (schema minItems 1), so neither has this list.
    sources: [...new Set(p.sources.map((s) => s.name))].sort() as ProfileCard["sources"],
  };
}

/** 0 to 6, as COMPLETENESS_SQL in dbProfiles.ts: browsing shows the fuller profiles first. */
export function completeness(p: Profile): number {
  const words = p.description.trim().split(/\s+/).filter(Boolean).length;
  return [words >= 8, p.skills.length > 0, p.services.length > 0, p.website != null, p.sector != null,
    p.region != null].filter(Boolean).length;
}

function matches(p: Profile, f: SearchFilters): boolean {
  if (f.type && p.type !== f.type) return false;
  // Lists match any of their values, like the database.
  if (f.sector?.length && !f.sector.includes(p.sector ?? "")) return false;
  if (f.region?.length && !f.region.includes(p.region ?? "")) return false;
  if (f.skill && !p.skills.includes(f.skill)) return false;
  if (f.source?.length && !p.sources.some((s) => f.source!.includes(s.name))) return false;
  if (f.cluster?.length && !(p.cluster && f.cluster.includes(p.cluster.id))) return false;
  if (!f.q) return true;
  const text = normalize([p.name, p.description, ...p.skills, ...p.services].join(" "));
  return normalize(f.q).split(/\s+/).filter(Boolean).every((word) => text.includes(word));
}

/** Serves the profiles in fixtures/profiles.json, so the web app can start before the database. */
// JSON imports widen literals ("sme" becomes string), so TypeScript cannot check the
// file itself; tests/profiles.test.ts validates every fixture against profile.json.
export function createFixtureProfileRepository(
  file: FixtureFile = data as unknown as FixtureFile,
): ProfileRepository {
  const byId = new Map(file.profiles.map((p) => [p.id, p]));
  const live = [...file.profiles].sort((a, b) =>
    completeness(b) - completeness(a) || a.name.localeCompare(b.name) || a.id.localeCompare(b.id));

  /**
   * The partner rows read the other way round, the same steps as clientsSql: rows naming a
   * profile merged into id count as id's, each client (as its survivor) keeps its best
   * score, and the list goes best score first, then by id.
   */
  function clientsOf(id: string): Recommendation[] {
    const best = new Map<string, FixtureRow & { client: Profile }>();
    for (const [subjectId, rows] of Object.entries(file.partners)) {
      const client = byId.get(file.merged[subjectId] ?? subjectId);
      if (!client || client.id === id) continue;
      for (const row of rows) {
        if ((file.merged[row.id] ?? row.id) !== id) continue;
        const seen = best.get(client.id);
        if (!seen || row.score > seen.score) best.set(client.id, { ...row, client });
      }
    }
    return [...best.values()]
      .sort((a, b) => b.score - a.score || a.client.id.localeCompare(b.client.id))
      .map((row, i) => ({
        profile: toCard(row.client),
        rank: i + 1,
        score: row.score,
        matched_needs: row.matched_needs ?? [],
        inferred_from: row.inferred_from ?? [],
      }));
  }

  return {
    async search(f: SearchFilters): Promise<SearchResult> {
      const hits = live.filter((p) => matches(p, f));
      return { items: hits.slice(f.offset, f.offset + f.limit).map(toCard), total: hits.length };
    },

    async clusters(): Promise<Cluster[]> {
      const byCluster = new Map<number, Cluster>();
      for (const p of live) {
        if (!p.cluster) continue;
        const c = byCluster.get(p.cluster.id) ?? { id: p.cluster.id, label: p.cluster.label, size: 0 };
        c.size += 1;
        byCluster.set(c.id, c);
      }
      return [...byCluster.values()].sort((a, b) => a.id - b.id);
    },

    async analytics(): Promise<Analytics> {
      // Same counting as the database: each profile once per value, once per source it has.
      const count = (values: (p: Profile) => (string | null)[]): AnalyticsCount[] => {
        const counts = new Map<string | null, number>();
        for (const p of live) {
          for (const v of new Set(values(p))) counts.set(v, (counts.get(v) ?? 0) + 1);
        }
        return [...counts].map(([value, n]) => ({ value, count: n })).sort(byCountThenValue);
      };
      return {
        total: live.length,
        by_source: count((p) => p.sources.map((s) => s.name)),
        by_type: count((p) => [p.type]),
        by_sector: count((p) => [p.sector]),
        by_region: count((p) => [p.region]),
      };
    },

    async findById(id: string): Promise<ProfileLookup> {
      const survivorId = file.merged[id];
      if (survivorId) return { kind: "merged", survivorId };
      const profile = byId.get(id);
      return profile ? { kind: "found", profile } : { kind: "missing" };
    },

    async recommendations(id: string, kind: RecommendationKind, limit: number): Promise<RecommendationLookup> {
      const survivorId = file.merged[id];
      if (survivorId) return { kind: "merged", survivorId };
      if (!byId.has(id)) return { kind: "missing" };
      if (kind === "clients") return { kind: "found", items: clientsOf(id).slice(0, limit) };

      // Rule 21, the same steps as the SQL: survivor for merged targets, drop
      // unknown targets and the profile itself, keep each target's best rank.
      const seen = new Set<string>();
      const items: Recommendation[] = [];
      for (const row of file[kind][id] ?? []) {
        const target = byId.get(file.merged[row.id] ?? row.id);
        if (!target || target.id === id || seen.has(target.id)) continue;
        seen.add(target.id);
        items.push({
          profile: toCard(target),
          rank: items.length + 1,
          score: row.score,
          matched_needs: row.matched_needs ?? [],
          inferred_from: row.inferred_from ?? [],
        });
      }
      return { kind: "found", items: items.slice(0, limit) };
    },
  };
}
