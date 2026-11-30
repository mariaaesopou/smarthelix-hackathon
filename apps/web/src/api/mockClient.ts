import type {ApiClient} from "./client";
import {NotFoundError, type Analytics, type AnalyticsCount, type Cluster, type Profile, type ProfileCard, type Recommendation, type SearchParams} from "./types";
import data from "./mock/profiles.json";

const profiles = data as Profile[];
const DEFAULT_PER_PAGE = 20;
const MAX_PER_PAGE = 100;

// Lower case and strip accents, so "Αρτοποιείο" and "αρτοποιειο" match.
function normalize(text: string): string {
    return text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
}

function searchableText(p: Profile): string {
    return normalize(
        [p.name, p.description, p.sector ?? "", p.region ?? "", ...p.skills, ...p.services].join(" "),
    );
}

function matches(p: Profile, params: SearchParams): boolean {
    if (params.type && p.type !== params.type) return false;
    // A list matches any of its values, like the API.
    if (params.sector?.length && !params.sector.includes(p.sector ?? "")) return false;
    if (params.region?.length && !params.region.includes(p.region ?? "")) return false;
    // Exact match, like the API: "React" finds React, "react" does not.
    if (params.skill && !p.skills.includes(params.skill)) return false;
    if (params.source?.length && !p.sources.some((s) => params.source!.includes(s.name))) return false;
    if (params.cluster?.length && !(p.cluster && params.cluster.includes(p.cluster.id))) return false;
    if (!params.q) return true;
    const text = searchableText(p);
    // Every word of the query must appear somewhere, like the real API.
    return normalize(params.q)
        .split(/\s+/)
        .filter(Boolean)
        .every((word) => text.includes(word));
}

// The short form GET /profiles returns for each result.
function toCard(p: Profile): ProfileCard {
    const [first, ...rest] = p.sources;
    return {
        id: p.id,
        type: p.type,
        name: p.name,
        description: p.description,
        sector: p.sector,
        region: p.region,
        skills: p.skills,
        sources: [first.name, ...rest.map((s) => s.name)],
    };
}

// Same limits as the API: 10 by default, at most 20 (what the ML job stores).
const DEFAULT_SIMILAR = 10;
const MAX_SIMILAR = 20;

// Stand-in for the ML similarity job: shared skills count most, then same sector and region.
function similarity(a: Profile, b: Profile): number {
    const skillsA = new Set(a.skills.map((s) => s.toLowerCase()));
    const skillsB = new Set(b.skills.map((s) => s.toLowerCase()));
    const shared = [...skillsA].filter((s) => skillsB.has(s)).length;
    const union = new Set([...skillsA, ...skillsB]).size;
    const jaccard = union > 0 ? shared / union : 0;
    const sameSector = a.sector !== null && a.sector === b.sector ? 1 : 0;
    const sameRegion = a.region !== null && a.region === b.region ? 1 : 0;
    return 0.6 * jaccard + 0.25 * sameSector + 0.15 * sameRegion;
}

// Stand-in for the ML matching job: a partner offers (as a skill or service) something
// this profile needs; the score is the share of needs it covers.
function partnerMatch(profile: Profile, candidate: Profile): {score: number; matched: string[]} {
    const offers = new Set([...candidate.skills, ...candidate.services].map((s) => s.toLowerCase()));
    const matched = profile.needs.filter((n) => offers.has(n.toLowerCase()));
    return {score: profile.needs.length > 0 ? matched.length / profile.needs.length : 0, matched};
}

// Pretend to be a network call, so loading states are visible.
function delay<T>(value: T, ms = 300): Promise<T> {
    return new Promise((resolve) => setTimeout(() => resolve(value), ms));
}

export const mockClient: ApiClient = {
    async searchProfiles(params) {
        // Same limits as the API: page starts at 1, per_page is 1 to 100.
        const page = Math.max(1, Math.floor(params.page ?? 1));
        const per_page = Math.min(MAX_PER_PAGE, Math.max(1, Math.floor(params.per_page ?? DEFAULT_PER_PAGE)));
        const hits = profiles.filter((p) => matches(p, params));
        if (!params.q) hits.sort((a, b) => a.name.localeCompare(b.name));
        const start = (page - 1) * per_page;
        return delay({
            items: hits.slice(start, start + per_page).map(toCard),
            page,
            per_page,
            total: hits.length,
        });
    },

    async getProfile(id) {
        const profile = profiles.find((p) => p.id === id);
        await delay(null);
        if (!profile) throw new NotFoundError(`Profile ${id} not found`);
        return profile;
    },

    async getSimilar(id, limit = DEFAULT_SIMILAR) {
        const profile = profiles.find((p) => p.id === id);
        if (!profile) {
            await delay(null);
            throw new NotFoundError(`Profile ${id} not found`);
        }
        const n = Math.min(MAX_SIMILAR, Math.max(1, Math.floor(limit)));
        const items: Recommendation[] = profiles
            .filter((p) => p.id !== id)
            .map((p) => ({p, score: similarity(profile, p)}))
            .filter(({score}) => score > 0)
            .sort((a, b) => b.score - a.score || a.p.name.localeCompare(b.p.name))
            .slice(0, n)
            .map(({p, score}, i) => ({
                profile: toCard(p),
                rank: i + 1,
                score: Math.round(score * 100) / 100,
                matched_needs: [], // only filled for potential partners
            }));
        return delay(items, 450);
    },

    async getPartners(id, limit = DEFAULT_SIMILAR) {
        const profile = profiles.find((p) => p.id === id);
        if (!profile) {
            await delay(null);
            throw new NotFoundError(`Profile ${id} not found`);
        }
        const n = Math.min(MAX_SIMILAR, Math.max(1, Math.floor(limit)));
        const items: Recommendation[] = profiles
            .filter((p) => p.id !== id)
            .map((p) => ({p, ...partnerMatch(profile, p)}))
            .filter(({matched}) => matched.length > 0)
            .sort((a, b) => b.score - a.score || a.p.name.localeCompare(b.p.name))
            .slice(0, n)
            .map(({p, score, matched}, i) => ({
                profile: toCard(p),
                rank: i + 1,
                score: Math.round(score * 100) / 100,
                matched_needs: matched,
            }));
        return delay(items, 500);
    },

    // The mock data has no clustering run, like a database before the first one.
    async getClusters() {
        const byId = new Map<number, Cluster>();
        for (const p of profiles) {
            if (!p.cluster) continue;
            const c = byId.get(p.cluster.id) ?? {id: p.cluster.id, label: p.cluster.label, size: 0};
            c.size += 1;
            byId.set(c.id, c);
        }
        return delay([...byId.values()].sort((a, b) => a.id - b.id));
    },

    // Same counts as GET /analytics: largest first, then by value; null for an empty field.
    async getAnalytics() {
        const count = (values: (string | null)[]): AnalyticsCount[] => {
            const n = new Map<string | null, number>();
            for (const v of values) n.set(v, (n.get(v) ?? 0) + 1);
            return [...n]
                .map(([value, c]) => ({value, count: c}))
                .sort((a, b) => b.count - a.count || String(a.value).localeCompare(String(b.value)));
        };
        const analytics: Analytics = {
            total: profiles.length,
            by_source: count(profiles.flatMap((p) => p.sources.map((s) => s.name))),
            by_type: count(profiles.map((p) => p.type)),
            by_sector: count(profiles.map((p) => p.sector)),
            by_region: count(profiles.map((p) => p.region)),
        };
        return delay(analytics);
    },
};
