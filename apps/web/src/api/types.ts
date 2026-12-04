import type {Profile} from "@smarthelix/shared/generated";

// The shapes the team agreed on, generated from packages/shared/schemas.
export type {
    Analytics,
    AnalyticsCount,
    Cluster,
    Profile,
    ProfileCard,
    ProfilePage,
    Recommendation,
} from "@smarthelix/shared/generated";

export type ProfileType = Profile["type"];

export const TYPE_LABELS: Record<ProfileType, string> = {
    sme: "SME",
    young_entrepreneur: "Young entrepreneur",
    freelancer: "Freelancer",
};

// Display names of the sources the connectors import from (see db/migrations/*_sources.sql).
export const SOURCE_LABELS: Record<string, string> = {
    source_a: "SME platform",
    source_b: "Freelancer platform",
    freelancer: "Freelancer.com",
    osm: "OpenStreetMap",
    gemi: "ΓΕΜΗ (business registry)",
};

// Falls back to the raw name, so a newly added source still shows up.
export function sourceLabel(name: string): string {
    return SOURCE_LABELS[name] ?? name;
}

// The 13 administrative regions; the pipeline cleans every region to one of these names.
export const REGIONS = [
    "Attica",
    "Central Greece",
    "Central Macedonia",
    "Crete",
    "Eastern Macedonia and Thrace",
    "Epirus",
    "Ionian Islands",
    "North Aegean",
    "Peloponnese",
    "South Aegean",
    "Thessaly",
    "Western Greece",
    "Western Macedonia",
];

// Sectors used by the seed data and the mock sources.
export const SECTORS = [
    "advertising",
    "agriculture",
    "agritech",
    "consulting",
    "crafts",
    "creative",
    "design",
    "finance",
    "food",
    "hospitality",
    "it_services",
    "logistics",
    "marketing",
    "media",
    "retail",
    "software",
    "tourism",
    "transport",
];

// "food" becomes "Food" and "it_services" becomes "IT services" for display.
export function sectorLabel(sector: string): string {
    if (sector === "it_services") return "IT services";
    const text = sector.replace(/_/g, " ");
    return text.charAt(0).toUpperCase() + text.slice(1);
}

// Query parameters of GET /profiles.
export interface SearchParams {
    q?: string;
    type?: ProfileType;
    // Several values match any of them; sent as repeated parameters: ?region=Crete&region=Attica
    sector?: string[];
    region?: string[];
    skill?: string; // exact skill, e.g. "React"
    source?: string[]; // e.g. ["source_a"]
    cluster?: number[]; // ids from GET /clusters (current clustering run)
    page?: number; // starts at 1
    per_page?: number; // 1 to 100
}

// The API refuses to skip more than this many results (architecture rule 23).
export const MAX_OFFSET = 1000;

// Thrown when a profile does not exist, so pages can show "not found".
export class NotFoundError extends Error {}

// The server could not be reached at all (offline, API down, proxy error).
export class NetworkError extends Error {}

// The API answered with an error status. `message` is the API's own message (error.json).
export class ApiError extends Error {
    constructor(
        readonly status: number,
        message: string,
    ) {
        super(message);
    }
}
