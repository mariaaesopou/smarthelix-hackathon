import {useEffect, useState, type FormEvent, type RefObject} from "react";
import {useSearchParams} from "react-router";
import {
    api,
    MAX_OFFSET,
    NotFoundError,
    TYPE_LABELS,
    type Profile,
    type ProfilePage,
    type ProfileType,
    type Recommendation,
} from "../api";

// Data logic for the search and profile pages, so the pages only contain markup.

export const TYPES = Object.keys(TYPE_LABELS) as ProfileType[];

function isProfileType(value: string | null): value is ProfileType {
    return value !== null && (TYPES as string[]).includes(value);
}

// Results per page: enough to fill the screen. The API allows up to 100.
export const PER_PAGE = 20;

// The filters a user can set; all of them live in the URL next to q and page.
// Sector, region and source take several values (?region=Crete&region=Attica), matching any of them.
export const MULTI_FILTER_KEYS = ["sector", "region", "source"] as const;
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
    const page = Math.max(1, Number.parseInt(searchParams.get("page") ?? "1", 10) || 1);
    const filters: Filters = {type, sector, region, skill, source};
    // One per chip: a filter with two regions counts twice.
    const activeFilterCount = Object.values(filters).reduce(
        (n, v) => n + (Array.isArray(v) ? v.length : v ? 1 : 0),
        0,
    );
    // The lists are new arrays on every render, so the search reruns on the URL text instead.
    const queryKey = searchParams.toString();

    const [result, setResult] = useState<ProfilePage | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [loading, setLoading] = useState(false);

    // Runs on first render and again whenever the query, a filter or the page changes.
    useEffect(() => {
        let cancelled = false;
        setLoading(true);
        setError(null);
        api
            .searchProfiles({q, type, sector, region, skill, source, page, per_page: PER_PAGE})
            .then((res) => {
                if (!cancelled) setResult(res);
            })
            .catch((err: unknown) => {
                if (!cancelled) setError(err instanceof Error ? err.message : "Something went wrong");
            })
            .finally(() => {
                if (!cancelled) setLoading(false);
            });
        // Cleanup: if the search changes before this request finishes, ignore its answer.
        return () => {
            cancelled = true;
        };
        // queryKey covers every parameter used above.
    }, [queryKey]);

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
    };
}

// Profiles already asked for, so opening one can wait for its data before animating, and
// hovering a listing can load it early. Failed requests are dropped so they can be retried.
const profileRequests = new Map<string, Promise<Profile>>();
const loadedProfiles = new Map<string, Profile>();

export function loadProfile(id: string): Promise<Profile> {
    let request = profileRequests.get(id);
    if (!request) {
        request = api.getProfile(id).then((p) => {
            loadedProfiles.set(id, p);
            return p;
        });
        request.catch(() => profileRequests.delete(id));
        profileRequests.set(id, request);
    }
    return request;
}

export function useProfile(id: string) {
    const [state, setState] = useState<{id: string; profile: Profile | null; error: string | null}>({
        id,
        profile: loadedProfiles.get(id) ?? null,
        error: null,
    });

    useEffect(() => {
        let cancelled = false;
        loadProfile(id)
            .then((p) => {
                if (!cancelled) setState({id, profile: p, error: null});
            })
            .catch((err: unknown) => {
                if (cancelled) return;
                setState({
                    id,
                    profile: null,
                    error:
                        err instanceof NotFoundError
                            ? "We couldn't find this profile."
                            : "Something went wrong loading this profile.",
                });
            });
        return () => {
            cancelled = true;
        };
    }, [id]);

    // A profile that is already loaded shows in the very first render, with no skeleton in between.
    if (state.id === id) return {profile: state.profile, error: state.error};
    return {profile: loadedProfiles.get(id) ?? null, error: null};
}

// Similar profiles of one profile. Loads after the profile itself, so it never holds up
// the detail card; an empty list means the similarity job has not produced any yet.
export function useSimilarProfiles(id: string) {
    const [state, setState] = useState<{id: string; items: Recommendation[] | null; failed: boolean}>({
        id,
        items: null,
        failed: false,
    });

    useEffect(() => {
        let cancelled = false;
        api.getSimilar(id)
            .then((items) => {
                if (!cancelled) setState({id, items, failed: false});
            })
            .catch(() => {
                if (!cancelled) setState({id, items: null, failed: true});
            });
        return () => {
            cancelled = true;
        };
    }, [id]);

    // While a new id loads, do not show the previous profile's list.
    if (state.id !== id) return {items: null, failed: false};
    return {items: state.items, failed: state.failed};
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
