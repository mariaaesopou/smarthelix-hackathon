import type {ApiClient} from "./client";
import {
    ApiError,
    NetworkError,
    NotFoundError,
    type Analytics,
    type Cluster,
    type Profile,
    type ProfilePage,
    type Recommendation,
    type SearchParams,
} from "./types";

// vite.config.ts forwards /api/* to the API container (http://api:3000).
const BASE_URL = "/api";

// Errors come back as NotFoundError (404), ApiError (other statuses, with the API's message)
// or NetworkError (no answer), so the pages can tell the user what happened.
async function getJson<T>(path: string): Promise<T> {
    let res: Response;
    try {
        res = await fetch(`${BASE_URL}${path}`);
    } catch {
        throw new NetworkError(`No answer for ${path}`);
    }
    if (res.status === 404) throw new NotFoundError(`Not found: ${path}`);
    // The dev proxy answers 502/504 when the API container is down: same as no answer.
    if (res.status === 502 || res.status === 504) throw new NetworkError(`API unreachable (${res.status})`);
    if (!res.ok) {
        const body = (await res.json().catch(() => null)) as {message?: string} | null;
        throw new ApiError(res.status, body?.message ?? `API error ${res.status} on ${path}`);
    }
    return (await res.json()) as T;
}

// For /profiles/{id}...: an id the API rejects as malformed (400) cannot exist either.
async function getProfileJson<T>(path: string): Promise<T> {
    try {
        return await getJson<T>(path);
    } catch (err) {
        if (err instanceof ApiError && err.status === 400) throw new NotFoundError(err.message);
        throw err;
    }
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
    getProfile: (id) => getProfileJson<Profile>(`/profiles/${encodeURIComponent(id)}`),
    // A merged profile answers with a redirect to its survivor; fetch follows it.
    getSimilar: (id, limit) =>
        getProfileJson<Recommendation[]>(
            `/profiles/${encodeURIComponent(id)}/similar${limit ? `?limit=${limit}` : ""}`,
        ),
    getPartners: (id, limit) =>
        getProfileJson<Recommendation[]>(
            `/profiles/${encodeURIComponent(id)}/partners${limit ? `?limit=${limit}` : ""}`,
        ),
    getClients: (id, limit) =>
        getProfileJson<Recommendation[]>(
            `/profiles/${encodeURIComponent(id)}/clients${limit ? `?limit=${limit}` : ""}`,
        ),
    getClusters: () => getJson<Cluster[]>("/clusters"),
    getAnalytics: () => getJson<Analytics>("/analytics"),
};
