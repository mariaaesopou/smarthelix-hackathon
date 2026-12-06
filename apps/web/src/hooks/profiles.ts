import {useEffect, useState, type FormEvent, type RefObject} from "react";
import {useSearchParams} from "react-router";
import {
    api,
    MAX_OFFSET,
    NotFoundError,
    TYPE_LABELS,
    type Profile,
    type ProfilePage,
    type Cluster,
    type ProfileType,
    type Recommendation,
} from "../api";
import {errorText, type ErrorText} from "../api/errorText";
import {ApiError} from "../api/types";

// Data logic for the search and profile pages, so the pages only contain markup.

export const TYPES = Object.keys(TYPE_LABELS) as ProfileType[];

function isProfileType(value: string | null): value is ProfileType {
    return value !== null && (TYPES as string[]).includes(value);
}

// Results per page: enough to fill the screen. The API allows up to 100.
export const PER_PAGE = 20;

// The filters a user can set; all of them live in the URL next to q and page.
// Sector, region, source and cluster take several values (?region=Crete&region=Attica),
// matching any of them. Cluster values are the ids of GET /clusters.
export const MULTI_FILTER_KEYS = ["sector", "region", "source", "cluster"] as const;
export type MultiFilterKey = (typeof MULTI_FILTER_KEYS)[number];
export type SingleFilterKey = "type" | "skill";
export type FilterKey = SingleFilterKey | MultiFilterKey;
export type Filters = {[K in SingleFilterKey]?: string} & {[K in MultiFilterKey]?: string[]};

function isMultiKey(key: string): key is MultiFilterKey {
    return (MULTI_FILTER_KEYS as readonly string[]).includes(key);
}

// All values of a repeated parameter, without blanks or repeats.
function getList(params: URLSearchParams, key: string): string[] | undefined {
    const values = [...new Set(params.getAll(key).filter(Boolean))];
    return values.length > 0 ? values : undefined;
}

// Search state lives in the URL (?q=...&type=...&page=2), so it survives opening a profile,
// a refresh and the Back button.
export function useProfileSearch() {
    const [searchParams, setSearchParams] = useSearchParams();
    const q = searchParams.get("q") ?? "";
    const rawType = searchParams.get("type");
    const type = isProfileType(rawType) ? rawType : undefined;
    const sector = getList(searchParams, "sector");
    const region = getList(searchParams, "region");
    const skill = searchParams.get("skill") ?? undefined;
    const source = getList(searchParams, "source");
    const cluster = getList(searchParams, "cluster");
    // Only whole numbers go to the API; anything else in the URL is ignored.
    const clusterIds = cluster?.map(Number).filter((n) => Number.isInteger(n) && n >= 0);
    const page = Math.max(1, Number.parseInt(searchParams.get("page") ?? "1", 10) || 1);
    const filters: Filters = {type, sector, region, skill, source, cluster};
    // One per chip: a filter with two regions counts twice.
    const activeFilterCount = Object.values(filters).reduce(
        (n, v) => n + (Array.isArray(v) ? v.length : v ? 1 : 0),
        0,
    );
    // The lists are new arrays on every render, so the search reruns on the URL text instead.
    const queryKey = searchParams.toString();

    const [result, setResult] = useState<ProfilePage | null>(null);
    const [error, setError] = useState<(ErrorText & {tooDeep: boolean}) | null>(null);
    const [loading, setLoading] = useState(false);
    // Bumped by retry(), to run the same search again.
    const [attempt, setAttempt] = useState(0);

    // Runs on first render and again whenever the query, a filter or the page changes.
    useEffect(() => {
        let cancelled = false;
        setLoading(true);
        setError(null);
        api
            .searchProfiles({q, type, sector, region, skill, source, cluster: clusterIds, page, per_page: PER_PAGE})
            .then((res) => {
                if (!cancelled) setResult(res);
            })
            .catch((err: unknown) => {
                if (cancelled) return;
                // The API refuses pages past its offset cap (400): say so, and offer page 1.
                // Same check as the API, so a 400 for another reason (say, too many values in
                // one filter) gets the generic message instead.
                const tooDeep = err instanceof ApiError && err.status === 400 && (page - 1) * PER_PAGE > MAX_OFFSET;
                setError(
                    tooDeep
                        ? {
                              title: "This page is too far back",
                              detail: "Only about the first 1,000 results can be browsed. Narrow the search with a filter, or start from the first page.",
                              canRetry: false,
                              tooDeep,
                          }
                        : {...errorText(err, "profiles"), tooDeep},
                );
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        // Cleanup: if the search changes before this request finishes, ignore its answer.
        return () => {
            cancelled = true;
        };
        // queryKey covers every parameter used above.
    }, [queryKey, attempt]);

    // Changes only the given keys and keeps the rest. Any change other than the page
    // starts again from page 1, because the old page number may no longer exist.
    function updateParams(patch: Filters & {q?: string; page?: number}) {
        const next = new URLSearchParams(searchParams);
        for (const [key, value] of Object.entries(patch)) {
            next.delete(key);
            if (Array.isArray(value)) {
                if (isMultiKey(key)) value.forEach((v) => next.append(key, v));
            } else if (value !== undefined && value !== "" && !(key === "page" && value === 1)) {
                next.set(key, String(value));
            }
        }
        if (!("page" in patch)) next.delete("page");
        setSearchParams(next);
    }

    function clearFilters() {
        updateParams({type: undefined, sector: undefined, region: undefined, skill: undefined, source: undefined});
    }

    function clearAll() {
        setSearchParams({});
    }

    function handleSubmit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        const value = new FormData(event.currentTarget).get("q")?.toString().trim() ?? "";
        updateParams({q: value});
    }

    // Last page the API can serve: it skips at most MAX_OFFSET results.
    const totalPages = result ? Math.ceil(result.total / PER_PAGE) : 0;
    const lastPage = Math.min(totalPages, Math.floor(MAX_OFFSET / PER_PAGE) + 1);

    return {
        q,
        type,
        filters,
        activeFilterCount,
        page,
        lastPage,
        totalPages,
        result,
        error,
        loading,
        updateParams,
        clearFilters,
        clearAll,
        handleSubmit,
        retry: () => setAttempt((n) => n + 1),
    };
}

// Profiles already asked for, so opening one can wait for its data before animating, and
// hovering a listing can load it early. Failed requests are dropped so they can be retried.
// Entries live 60 s, so after a sync an opened profile shows new data on its next open
// without a page refresh.
const PROFILE_TTL_MS = 60_000;

interface CachedProfile {
    request: Promise<Profile>;
    profile?: Profile; // set once the request has answered
    at: number; // when it was asked for
}

const profileCache = new Map<string, CachedProfile>();

function isFresh(entry: CachedProfile): boolean {
    return Date.now() - entry.at < PROFILE_TTL_MS;
}

// The loaded profile for `id` while it is fresh, else null.
function cachedProfile(id: string): Profile | null {
    const entry = profileCache.get(id);
    return entry && isFresh(entry) ? (entry.profile ?? null) : null;
}

export function loadProfile(id: string): Promise<Profile> {
    const existing = profileCache.get(id);
    if (existing && isFresh(existing)) return existing.request;

    const entry: CachedProfile = {at: Date.now(), request: Promise.resolve(null as never)};
    entry.request = api.getProfile(id).then((p) => {
        entry.profile = p;
        // A merged id answers with its survivor (the API's 307): keep it under that id too,
        // so opening the survivor right after needs no new request.
        if (p.id !== id) profileCache.set(p.id, {at: entry.at, request: entry.request, profile: p});
        return p;
    });
    // Failed requests are dropped so they can be retried.
    entry.request.catch(() => {
        if (profileCache.get(id) === entry) profileCache.delete(id);
    });
    profileCache.set(id, entry);
    return entry.request;
}

export function useProfile(id: string) {
    const [state, setState] = useState<{id: string; profile: Profile | null; error: ErrorText | null}>({
        id,
        profile: cachedProfile(id),
        error: null,
    });
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        let cancelled = false;
        loadProfile(id)
            .then((p) => {
                if (!cancelled) setState({id, profile: p, error: null});
            })
            .catch((err: unknown) => {
                if (!cancelled) setState({id, profile: null, error: errorText(err, "this profile")});
            });
        return () => {
            cancelled = true;
        };
    }, [id, attempt]);

    // Try again: back to the skeleton, then a new request (failed ones are not cached).
    const retry = () => {
        setState({id, profile: null, error: null});
        setAttempt((n) => n + 1);
    };

    // A profile that is already loaded shows in the very first render, with no skeleton in between.
    if (state.id === id) return {profile: state.profile, error: state.error, retry};
    return {profile: cachedProfile(id), error: null, retry};
}

// Similar profiles, potential partners or potential clients of one profile. Loads after the profile itself, so it
// never holds up the detail card; an empty list means the ML job has not produced any yet.
export function useRecommendations(id: string, kind: "similar" | "partners" | "clients") {
    const [state, setState] = useState<{id: string; items: Recommendation[] | null; failed: boolean}>({
        id,
        items: null,
        failed: false,
    });

    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        let cancelled = false;
        (kind === "similar" ? api.getSimilar(id) : kind === "partners" ? api.getPartners(id) : api.getClients(id))
            .then((items) => {
                if (!cancelled) setState({id, items, failed: false});
            })
            .catch(() => {
                if (!cancelled) setState({id, items: null, failed: true});
            });
        return () => {
            cancelled = true;
        };
    }, [id, kind, attempt]);

    const retry = () => {
        setState({id, items: null, failed: false});
        setAttempt((n) => n + 1);
    };

    // While a new id loads, do not show the previous profile's list.
    if (state.id !== id) return {items: null, failed: false, retry};
    return {items: state.items, failed: state.failed, retry};
}

export function useSimilarProfiles(id: string) {
    return useRecommendations(id, "similar");
}

// Potential partners, with matched_needs: the needs of this profile each partner offers.
export function usePartners(id: string) {
    return useRecommendations(id, "partners");
}

// Potential clients: the profiles whose partners include this one. matched_needs are the
// client's needs that this profile offers.
export function useClients(id: string) {
    return useRecommendations(id, "clients");
}

// The clusters of the current run, loaded once per page load and shared by every caller.
// A failed request is forgotten, so Try again (or the next page load) asks again.
let clustersRequest: Promise<Cluster[]> | null = null;

export function useClusters(): {clusters: Cluster[]; failed: boolean; retry: () => void} {
    const [clusters, setClusters] = useState<Cluster[]>([]);
    const [failed, setFailed] = useState(false);
    const [attempt, setAttempt] = useState(0);
    useEffect(() => {
        let cancelled = false;
        const request = (clustersRequest ??= api.getClusters());
        request
            .then((c) => {
                if (cancelled) return;
                setClusters(c);
                setFailed(false);
            })
            .catch(() => {
                if (clustersRequest === request) clustersRequest = null;
                if (!cancelled) setFailed(true);
            });
        return () => {
            cancelled = true;
        };
    }, [attempt]);
    const retry = () => {
        setFailed(false);
        setAttempt((n) => n + 1);
    };
    return {clusters, failed, retry};
}

// On narrow screens the detail panel sits above the list, so bring it into view when a profile opens.
export function useScrollIntoViewOnMobile(ref: RefObject<HTMLElement | null>, key: string) {
    useEffect(() => {
        if (ref.current && window.matchMedia("(max-width: 900px)").matches) {
            ref.current.scrollIntoView({behavior: "smooth", block: "start"});
        }
    }, [ref, key]);
}

export function initials(name: string): string {
    return name
        .split(/\s+/)
        .filter(Boolean)
        .slice(0, 2)
        .map((w) => w[0]!.toUpperCase())
        .join("");
}

export function formatDate(iso: string): string {
    const date = new Date(iso);
    return Number.isNaN(date.getTime())
        ? iso
        : date.toLocaleDateString(undefined, {day: "numeric", month: "short", year: "numeric"});
}
