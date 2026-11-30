import type {ApiClient} from "./client";
import {NotFoundError, type Cluster, type Profile, type ProfilePage, type Recommendation, type SearchParams} from "./types";

// vite.config.ts forwards /api/* to the API container (http://api:3000).
const BASE_URL = "/api";

async function getJson<T>(path: string): Promise<T> {
    const res = await fetch(`${BASE_URL}${path}`);
    if (res.status === 404) throw new NotFoundError(`Not found: ${path}`);
    if (!res.ok) throw new Error(`API error ${res.status} on ${path}`);
    return (await res.json()) as T;
}

// { q: "design", region: ["Crete", "Attica"], page: 2 } becomes "?q=design&region=Crete&region=Attica&page=2".
function toQueryString(params: SearchParams): string {
    const qs = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
        if (Array.isArray(value)) value.forEach((v) => qs.append(key, String(v)));
        else if (value !== undefined && value !== "") qs.set(key, String(value));
    }
    const text = qs.toString();
    return text ? `?${text}` : "";
}

export const httpClient: ApiClient = {
    searchProfiles: (params) => getJson<ProfilePage>(`/profiles${toQueryString(params)}`),
    getProfile: (id) => getJson<Profile>(`/profiles/${encodeURIComponent(id)}`),
    // A merged profile answers with a redirect to its survivor; fetch follows it.
    getSimilar: (id, limit) =>
        getJson<Recommendation[]>(
            `/profiles/${encodeURIComponent(id)}/similar${limit ? `?limit=${limit}` : ""}`,
        ),
    getPartners: (id, limit) =>
        getJson<Recommendation[]>(
            `/profiles/${encodeURIComponent(id)}/partners${limit ? `?limit=${limit}` : ""}`,
        ),
    getClusters: () => getJson<Cluster[]>("/clusters"),
};
