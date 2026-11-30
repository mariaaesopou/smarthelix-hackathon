import type {Analytics, Cluster, Profile, ProfilePage, Recommendation, SearchParams} from "./types";

// Everything the pages may ask the back end for. The mock and the real
// client both implement this, so the pages never know which one they use.
export interface ApiClient {
    searchProfiles(params: SearchParams): Promise<ProfilePage>;
    getProfile(id: string): Promise<Profile>;
    // GET /profiles/{id}/similar: best match first; empty until the similarity job has run.
    getSimilar(id: string, limit?: number): Promise<Recommendation[]>;
    // GET /profiles/{id}/partners: best first; matched_needs says which of this profile's
    // needs each partner offers. Empty until the matching job has run.
    getPartners(id: string, limit?: number): Promise<Recommendation[]>;
    // GET /clusters: the clusters of the current clustering run, for the cluster filter.
    getClusters(): Promise<Cluster[]>;
    // GET /analytics: live profiles counted per source, type, sector and region.
    getAnalytics(): Promise<Analytics>;
}
