// From ../api/types and not ../api, so the unit tests load it without the HTTP client.
import {TYPE_LABELS, type Profile, type Recommendation} from "../api/types";

// Why a recommendation got its score, worked out in the browser from the two profiles.
// Nothing is recomputed: the score stays the ML job's. For partners this is exact (the needs
// covered and the two boosts are what the formula adds up). For similar profiles it is an
// approximation: the job also weighs every word by how rare it is and joins forms of a Greek
// word (stemming), so the shared words listed here are a guide, not the sum behind the number
// (docs/report/ml.md, "Scoring logic").

// The same clean-up as the ML job: lowercase, no Greek accents, final ς as σ.
function fold(text: string): string {
    return text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/ς/g, "σ");
}

// Words that say nothing about what a profile does: stopwords, and the stock phrases every
// description is written with ("we offer", "οι υπηρεσίες μας"). The job weighs these near
// zero (they are in almost every profile), so listing them would explain nothing.
const FILLER = new Set(
    fold(
        "and the of in for to with on at by from or an as is are we our us you your it its this that " +
            "be have has more over than also all any into about around built based offer offers provide " +
            "provides specialises specialise specializes specialize experienced experience services service " +
            "years year five ten many new work working company companies business help clients " +
            "και του της των το τα τη την τον σε στο στη στην στον στα στους με για από απο ως οι η ο " +
            "μας σας που πάνω πανω χρόνια χρονια πέντε εμπειρία εμπειρια υπηρεσίες υπηρεσιες " +
            "προσφέρουμε προσφερουμε εξειδικευόμαστε εξειδικευομαστε γύρω γυρω ειδικευόμαστε",
    ).split(" "),
);

// Words of a text, folded for comparing, each with the first way it was written in this text.
function words(text: string, skip: Set<string>): Map<string, string> {
    const out = new Map<string, string>();
    for (const raw of text.match(/[\p{L}\p{N}][\p{L}\p{N}.+#-]*/gu) ?? []) {
        const original = raw.replace(/[.-]+$/, "");
        const key = fold(original);
        if (key.length < 2 || /^\d+$/.test(key) || FILLER.has(key) || skip.has(key)) continue;
        if (!out.has(key)) out.set(key, original.toLowerCase());
    }
    return out;
}

const nameWords = (name: string) => new Set(fold(name).split(/[^\p{L}\p{N}]+/u));

export interface SimilarReasons {
    // Skills both list, as the open profile writes them.
    skills: string[];
    // Other words both use in their description, services or skills.
    words: string[];
}

// The parts of a profile the similarity job reads. A full Profile has services; a card from a
// list does not, so a card compares on less until the full profile is loaded.
type Compared = Pick<Profile, "name" | "description" | "skills"> & {services?: string[]};

// Similar profiles: the job scores how much two profiles use the same words (cosine of TF-IDF
// vectors over description, services and skills; rarer words count more).
export function similarReasons(open: Compared, other: Compared): SimilarReasons {
    const otherSkills = new Set(other.skills.map(fold));
    const skills = open.skills.filter((s) => otherSkills.has(fold(s)));

    // A profile's own name is not a feature in the job either.
    const skip = new Set([...nameWords(open.name), ...nameWords(other.name)]);
    const inSkills = new Set(skills.flatMap((s) => [...words(s, skip).keys()]));
    const text = (p: Compared) => [p.description, ...(p.services ?? []), ...p.skills].join(" ");
    const mine = words(text(open), skip);
    const theirs = words(text(other), skip);
    const shared = [...mine].filter(([key]) => theirs.has(key) && !inSkills.has(key)).map(([, shown]) => shown);
    return {skills, words: shared};
}

export interface PartnerReasons {
    covered: string[];
    // Needs of the open profile this partner does not offer.
    notCovered: string[];
    sameRegion: string | null;
    // The partner's type when it differs from the open profile's.
    otherType: string | null;
}

// Potential partners: mostly how many of the open profile's needs the partner offers (rarer
// needs count more), plus two small boosts: same region, and a different kind of business.
export function partnerReasons(open: Profile, item: Recommendation): PartnerReasons {
    const covered = new Set(item.matched_needs.map(fold));
    return {
        covered: item.matched_needs,
        notCovered: open.needs.filter((n) => !covered.has(fold(n))),
        ...boosts(open, item),
    };
}

export interface ClientReasons {
    // Needs of the client that the open profile offers.
    offered: string[];
    sameRegion: string | null;
    // The client's type when it differs from the open profile's.
    otherType: string | null;
}

// Potential clients: the same pairs and scores as potential partners, seen from the profile
// that offers. Mostly how many of the client's needs the open profile offers, plus the same two
// boosts, which work both ways. The client's other needs are not listed: a list row carries only
// the client's card, without its needs.
export function clientReasons(open: Profile, item: Recommendation): ClientReasons {
    return {offered: item.matched_needs, ...boosts(open, item)};
}

function boosts(open: Profile, item: Recommendation): Pick<PartnerReasons, "sameRegion" | "otherType"> {
    return {
        sameRegion: open.region && open.region === item.profile.region ? open.region : null,
        otherType: open.type !== item.profile.type ? TYPE_LABELS[item.profile.type] : null,
    };
}

