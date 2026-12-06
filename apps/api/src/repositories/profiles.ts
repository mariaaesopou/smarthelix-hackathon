import type {
  Analytics, AnalyticsCount, Cluster, Profile, ProfileCard, Recommendation,
} from "@smarthelix/shared/generated";

export type ProfileType = Profile["type"];

/** Filters of GET /profiles, already validated by the route. */
export interface SearchFilters {
  q?: string;
  type?: ProfileType;
  /** Lists match any of their values; an empty or missing list switches the filter off. */
  sector?: string[];
  region?: string[];
  skill?: string;
  source?: string[];
  /** Cluster ids of the current clustering run; matches any of them. */
  cluster?: number[];
  limit: number;
  offset: number;
}

export interface SearchResult {
  items: ProfileCard[];
  /** Matching profiles on all pages. */
  total: number;
}

/**
 * Result of looking up one profile. A merged profile points at the profile it
 * was merged into (architecture rule 22); deleted and unknown ids are "missing".
 */
export type ProfileLookup =
  | { kind: "found"; profile: Profile }
  | { kind: "merged"; survivorId: string }
  | { kind: "missing" };

/**
 * similar: the similar_profiles table; partners: potential_partners. clients reads
 * potential_partners the other way round: the profiles that list this one as a partner.
 */
export type RecommendationKind = "similar" | "partners" | "clients";

/**
 * Result of asking for a profile's recommendations. Items follow rule 21: a merged
 * target is replaced by its survivor, deleted targets and the profile itself are
 * dropped, each target appears once at its best rank, and ranks restart at 1.
 * No current ML run, or no rows, gives an empty list. Clients come from many lists, so
 * their ranks are not comparable: they are ordered by score instead (see clientsSql).
 */
export type RecommendationLookup =
  | { kind: "found"; items: Recommendation[] }
  | { kind: "merged"; survivorId: string }
  | { kind: "missing" };

/** Where profiles come from. Fixtures and the database both implement it. */
export interface ProfileRepository {
  search(filters: SearchFilters): Promise<SearchResult>;
  findById(id: string): Promise<ProfileLookup>;
  recommendations(id: string, kind: RecommendationKind, limit: number): Promise<RecommendationLookup>;
  /** Clusters of the current clustering run with their live sizes; empty before the first run. */
  clusters(): Promise<Cluster[]>;
  /** Live profiles counted per source, type, sector and region (analytics.json). */
  analytics(): Promise<Analytics>;
}

/** The order of every analytics list: largest count first, then by value, empty value last. */
export function byCountThenValue(a: AnalyticsCount, b: AnalyticsCount): number {
  if (a.count !== b.count) return b.count - a.count;
  if (a.value === b.value) return 0;
  if (a.value === null) return 1;
  if (b.value === null) return -1;
  return a.value < b.value ? -1 : 1;
}
