// Generated from schemas/. Do not edit; run pnpm generate.

/**
 * How many live profiles have one value of a field: an item of the lists in GET /analytics.
 */
export interface AnalyticsCount {
  /**
   * The value, e.g. "Crete" or "source_b"; null counts the profiles where the field is empty.
   */
  value: string | null;
  count: number;
}

/**
 * Response of GET /analytics: counts of live profiles (merged and deleted ones are left out). Each list is ordered by count, largest first, then by value.
 */
export interface Analytics {
  /**
   * Live profiles.
   */
  total: number;
  /**
   * Profiles per source. A profile merged from several sources counts once in each, so these counts can add up to more than total.
   */
  by_source: AnalyticsCount[];
  by_type: AnalyticsCount[];
  by_sector: AnalyticsCount[];
  by_region: AnalyticsCount[];
}

export interface ClusterAssignment {
  profile_id: string;
  cluster_id: number;
  label: string;
}

/**
 * One group of the current clustering run: an item of GET /clusters.
 */
export interface Cluster {
  /**
   * Cluster number in the current run; the value of the cluster filter of GET /profiles.
   */
  id: number;
  /**
   * Top terms of the cluster, e.g. "finance · consulting · funding".
   */
  label: string;
  /**
   * Live profiles in the cluster.
   */
  size: number;
}

/**
 * Body of every API error response (Fastify's default shape).
 */
export interface ApiError {
  statusCode: number;
  /**
   * HTTP status text, such as Not Found.
   */
  error: string;
  message: string;
}

/**
 * Payload of a job on the etl queue (apps/worker EtlJobData). POST /sync/{source} creates the sync_runs row first and uses its id as the job id (architecture rule 8).
 */
export interface EtlJob {
  /**
   * sync_runs row the connector continues; omitted for a run started outside the API.
   */
  syncRunId?: string;
  source: string;
  mode: "full" | "incremental";
}

/**
 * One public Freelancer.com profile, as the freelancer connector keeps it from GET /users/0.1/users/directory. The live API returns about 40 fields; the connector picks only these before validating, so everything else (hourly rate, last name, email, reputation) never enters the pipeline. Maps to NormalizedRecord with type freelancer.
 */
export interface FreelancerRecord {
  /**
   * Freelancer user id. Maps to source_id.
   */
  id: number;
  /**
   * Used only to build original_url (https://www.freelancer.com/u/<username>).
   */
  username: string;
  /**
   * The name Freelancer shows publicly (usually first name and initial). Maps to name; the username is the fallback.
   */
  public_name: string | null;
  /**
   * freelancer, employer or both (chosen_role, else role). Employer-only accounts are skipped.
   */
  role: string | null;
  /**
   * Maps to description.
   */
  profile_description: string | null;
  /**
   * Language code such as el or en. Maps to languages.
   */
  primary_language: string | null;
  /**
   * Country name; only Greece is imported.
   */
  country: string | null;
  /**
   * Free text, Greek or Latin script. With the next three fields, maps to region.
   */
  city: string | null;
  administrative_area: string | null;
  /**
   * Used only to place the profile in a region, never stored.
   */
  latitude: number | null;
  longitude: number | null;
  /**
   * Freelancer 'jobs' (skills) with their category. Names map to skills and services; the most frequent category maps to sector.
   */
  skills: {
    name: string;
    category: string | null;
  }[];
}

/**
 * One active company from the Greek business registry (ΓΕΜΗ open data API, GET /companies), as the gemi connector keeps it. The API returns about 30 fields; the connector picks only these before validating, so the persons list (partners, managers), tax number (ΑΦΜ), phone, fax, email, street address, capital and shares never enter the pipeline. Maps to NormalizedRecord with type young_entrepreneur (founded in the last three years) or sme.
 */
export interface GemiRecord {
  /**
   * The company's ΓΕΜΗ number (arGemi). Maps to source_id and original_url.
   */
  ar_gemi: string;
  /**
   * Registered name in Greek (coNameEl). Maps to name when the company has no distinctive title.
   */
  name: string;
  /**
   * First distinctive title in Greek (coTitlesEl), the name the business trades under. Maps to name; partnerships without one are skipped.
   */
  title: string | null;
  /**
   * Legal form (ΑΕ, ΙΚΕ, ΟΕ...). Sole traders (ΑΤΟΜΙΚΗ) are skipped: their registered name is a private person's name. Partnerships (ΟΕ, ΕΕ...) carry a partner's name by law, so they are imported only under a distinctive title.
   */
  legal_type: string;
  /**
   * Branches of a company are skipped; the company itself is imported.
   */
  is_branch: boolean;
  /**
   * Date the company was founded. Decides young_entrepreneur or sme.
   */
  incorporation_date: string | null;
  /**
   * The company's stated objective. Maps to description.
   */
  objective: string | null;
  /**
   * The company's website. Maps to website.
   */
  url: string | null;
  /**
   * ΓΕΜΗ prefecture (νομός) id. Maps to region.
   */
  prefecture_id: number | null;
  /**
   * Current activities (ΚΑΔ), main ones first. Map to sector and services.
   */
  activities: {
    /**
     * ΚΑΔ code, digits only (the first two are the NACE division).
     */
    code: string;
    description: string;
    /**
     * True for the main activity (Κύρια).
     */
    main: boolean;
  }[];
}

/**
 * Payload of a job on the ml queue (apps/worker MlJobData). Without batchId the run creates and closes its own batch.
 */
export interface MlJob {
  batchId?: string;
}

/**
 * Connector output, before resolution.
 */
export interface NormalizedRecord {
  source: string;
  source_id: string;
  original_url: string;
  source_updated_at: string | null;
  type: "sme" | "young_entrepreneur" | "freelancer";
  name: string;
  description: string;
  sector: string | null;
  region: string | null;
  skills: string[];
  services: string[];
  needs: string[];
  languages: string[];
  website: string | null;
}

/**
 * One named business in Greece (an office or a craft workshop) as the OpenStreetMap connector keeps it from the Overpass API. The connector picks only these fields before validating: phone numbers, emails and the editor's user name and id never enter the pipeline. Maps to NormalizedRecord with type sme. Data © OpenStreetMap contributors, ODbL.
 */
export interface OsmRecord {
  /**
   * OSM element type and id, such as node/123. Maps to source_id and original_url.
   */
  id: string;
  /**
   * Maps to name.
   */
  name: string;
  /**
   * The OSM key the business is tagged with.
   */
  category: "office" | "craft";
  /**
   * Its value, such as accountant or winery. Maps to sector and services; non-business kinds (government, embassy, school...) are skipped.
   */
  kind: string;
  /**
   * Maps to description; most businesses have none.
   */
  description: string | null;
  /**
   * website or contact:website. Maps to website.
   */
  website: string | null;
  /**
   * The brand tag: the chain a branch belongs to (a branch of ΔΕΗ, l'artigiano...). All branches of a chain become one profile, named by the brand. Absent or null for an independent business.
   */
  brand?: string | null;
  /**
   * The brand:wikidata tag (Q followed by digits). It names a chain whatever the spelling of its brand; without it the brand text does.
   */
  brand_wikidata?: string | null;
  /**
   * addr:city. With the coordinates, maps to region.
   */
  city: string | null;
  /**
   * The node, or the centre of a way or relation. Used only to place the business in a region.
   */
  latitude: number;
  longitude: number;
  /**
   * When the element was last edited. Maps to source_updated_at, so incremental runs ask only for newer edits.
   */
  updated_at: string;
}

export interface PotentialPartner {
  profile_id: string;
  partner_id: string;
  rank: number;
  score: number;
  reasons: {
    matched_needs: string[];
    /**
     * Set only when the profile states no needs and matched_needs were guessed by rules: every rule behind the match, in words, for example ["no website listed", "new business (young entrepreneur)"]. Absent when the needs are the profile's own.
     *
     * @minItems 1
     */
    inferred_from?: [string, ...string[]];
  };
}

/**
 * Summary of a profile in result lists, similar profiles and partners.
 */
export interface ProfileCard {
  id: string;
  type: "sme" | "young_entrepreneur" | "freelancer";
  name: string;
  description: string;
  sector: string | null;
  region: string | null;
  skills: string[];
  /**
   * Names of the sources this profile was built from.
   *
   * @minItems 1
   */
  sources: [string, ...string[]];
}

/**
 * Response of GET /profiles: one page of search results.
 */
export interface ProfilePage {
  items: ProfileCard[];
  page: number;
  per_page: number;
  /**
   * Number of matching profiles on all pages.
   */
  total: number;
}

export interface Profile {
  id: string;
  type: "sme" | "young_entrepreneur" | "freelancer";
  name: string;
  description: string;
  sector: string | null;
  region: string | null;
  skills: string[];
  services: string[];
  needs: string[];
  languages: string[];
  website: string | null;
  updated_at: string;
  /**
   * @minItems 1
   */
  sources: [
    {
      name: string;
      url: string;
      original_url: string;
    },
    ...{
      name: string;
      url: string;
      original_url: string;
    }[]
  ];
  /**
   * Current clustering result, or null before the first clustering run.
   */
  cluster: {
    id: number;
    label: string;
  } | null;
}

/**
 * One item of GET /profiles/{id}/similar, GET /profiles/{id}/partners or GET /profiles/{id}/clients.
 */
export interface Recommendation {
  profile: ProfileCard;
  rank: number;
  score: number;
  /**
   * For partners, needs of the requested profile that this one offers; for clients, needs of this profile that the requested one offers. Empty for similar profiles.
   */
  matched_needs: string[];
  /**
   * The rules that guessed matched_needs, in words, for example ["no website listed"], when the profile they are the needs of states none (the requested profile for partners, this one for clients). Empty when the needs are stated, and always empty for similar profiles.
   */
  inferred_from: string[];
}

/**
 * Payload of a job on the resolution queue (apps/worker ResolutionJobData).
 */
export interface ResolutionJob {
  syncRunId: string;
}

export interface SimilarProfile {
  profile_id: string;
  similar_id: string;
  rank: number;
  score: number;
}

/**
 * One profile as source A (SME platform) sends it from GET /a/profiles. The connector maps it to NormalizedRecord.
 */
export interface SourceARecord {
  /**
   * Maps to source_id.
   */
  id: string;
  /**
   * Maps to name.
   */
  company_name: string;
  /**
   * SME maps to type sme, Startup to young_entrepreneur.
   */
  category: "SME" | "Startup";
  /**
   * Maps to description.
   */
  summary: string;
  /**
   * Maps to sector.
   */
  industry: string | null;
  /**
   * Maps to region.
   */
  location: string | null;
  /**
   * Maps to skills.
   */
  capabilities: string[];
  /**
   * Maps to services.
   */
  products: string[];
  /**
   * Maps to needs.
   */
  looking_for: string[];
  languages: string[];
  website: string | null;
  /**
   * Maps to original_url.
   */
  profile_url: string;
  /**
   * Maps to source_updated_at; also the updated_since cursor.
   */
  last_modified: string;
}

/**
 * One freelancer as source B sends it in /b/export.json. The connector maps it to NormalizedRecord; every record has type freelancer.
 */
export interface SourceBRecord {
  /**
   * Maps to source_id.
   */
  ref: string;
  /**
   * Maps to name.
   */
  fullName: string;
  /**
   * Maps to description.
   */
  bio: string;
  /**
   * Maps to sector.
   */
  field: string | null;
  /**
   * Maps to region.
   */
  area: string | null;
  /**
   * Maps to skills.
   */
  expertise: string[];
  /**
   * Maps to services.
   */
  offers: string[];
  /**
   * Maps to needs.
   */
  seeking: string[];
  /**
   * Maps to languages.
   */
  speaks: string[];
  /**
   * Maps to website.
   */
  homepage: string | null;
  /**
   * Maps to original_url.
   */
  profileLink: string;
  /**
   * Maps to source_updated_at.
   */
  modifiedAt: string;
  /**
   * Not in the common schema; the connector must not store it.
   */
  hourlyRate: number;
  /**
   * Not in the common schema; the connector must not store it.
   */
  availability: "full-time" | "part-time" | "weekends";
}

/**
 * Response of POST /sync/{source}: one import run and its progress.
 */
export interface SyncRun {
  id: string;
  source: string;
  mode: "full" | "incremental";
  status: "queued" | "etl_running" | "etl_done" | "resolved" | "failed";
  /**
   * Records fetched, inserted, updated and so on.
   */
  counts: {
    [k: string]: number;
  };
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}
