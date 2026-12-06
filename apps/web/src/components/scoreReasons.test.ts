import assert from "node:assert/strict";
import {test} from "node:test";
import type {Profile, Recommendation} from "../api/types";
import {CLOSENESS, closeness} from "./numbers";
import {clientReasons, partnerReasons, similarReasons} from "./scoreReasons";

function profile(over: Partial<Profile>): Profile {
    return {
        id: "a",
        type: "sme",
        name: "Alpha Ltd",
        description: "",
        sector: null,
        region: null,
        skills: [],
        services: [],
        needs: [],
        languages: [],
        website: null,
        updated_at: "2026-12-01T00:00:00Z",
        sources: [{name: "source_a", url: "http://x", original_url: "http://x"}],
        ...over,
    } as Profile;
}

const card = (p: Profile): Recommendation["profile"] => ({
    id: p.id,
    type: p.type,
    name: p.name,
    description: p.description,
    sector: p.sector,
    region: p.region,
    skills: p.skills,
    sources: ["source_a"],
});

function partner(p: Profile, over: Partial<Recommendation> = {}): Recommendation {
    return {profile: card(p), rank: 1, score: 0.5, matched_needs: [], inferred_from: [], ...over};
}

test("similar: skills in common, whatever the case", () => {
    const open = profile({skills: ["VAT filing", "React"]});
    const other = profile({id: "b", name: "Beta", skills: ["vat filing", "Node.js"]});
    assert.deepEqual(similarReasons(open, other).skills, ["VAT filing"]);
});

test("similar: Greek words match without accents or final sigma, shown as the open profile writes them", () => {
    const open = profile({description: "Κατασκευή ιστοσελίδων για μικρές επιχειρήσεις"});
    const other = profile({id: "b", name: "Beta", description: "κατασκευη ιστοσελιδων"});
    assert.deepEqual(similarReasons(open, other).words, ["κατασκευή", "ιστοσελίδων"]);
});

test("similar: stock phrases, stopwords and the profiles' own names are left out", () => {
    const open = profile({name: "Olympus Software", description: "Olympus Software specialises in DevOps. We offer hosting."});
    const other = profile({id: "b", name: "Delta Software", description: "Delta Software specialises in hosting. We offer support."});
    assert.deepEqual(similarReasons(open, other).words, ["hosting"]);
});

test("similar: a word that is a shared skill is listed once, under skills", () => {
    const open = profile({skills: ["DevOps"], description: "DevOps and cloud"});
    const other = profile({id: "b", name: "Beta", skills: ["devops"], description: "devops, cloud"});
    const r = similarReasons(open, other);
    assert.deepEqual(r.skills, ["DevOps"]);
    assert.deepEqual(r.words, ["cloud"]);
});

test("similar: services count, once the full profile is there (a list card has none)", () => {
    const open = profile({services: ["bookkeeping"]});
    const other = profile({id: "b", name: "Beta", services: ["bookkeeping"]});
    assert.deepEqual(similarReasons(open, card(other)).words, []);
    assert.deepEqual(similarReasons(open, other).words, ["bookkeeping"]);
});

test("partners: needs offered and not offered, compared without accents", () => {
    const open = profile({needs: ["Τήρηση βιβλίων", "website maintenance"]});
    const r = partnerReasons(open, partner(profile({id: "b"}), {matched_needs: ["τηρηση βιβλιων"]}));
    assert.deepEqual(r.covered, ["τηρηση βιβλιων"]);
    assert.deepEqual(r.notCovered, ["website maintenance"]);
});

test("partners: the two boosts, same region and a different kind of business", () => {
    const open = profile({region: "Attica", type: "sme"});
    const near = partnerReasons(open, partner(profile({id: "b", region: "Attica", type: "freelancer"})));
    assert.equal(near.sameRegion, "Attica");
    assert.equal(near.otherType, "Freelancer");
    const far = partnerReasons(open, partner(profile({id: "c", region: "Crete", type: "sme"})));
    assert.equal(far.sameRegion, null);
    assert.equal(far.otherType, null);
});

test("partners: no region on either side is not the same region", () => {
    const r = partnerReasons(profile({region: null}), partner(profile({id: "b", region: null})));
    assert.equal(r.sameRegion, null);
});

test("clients: the client's needs this profile offers, and the same two boosts seen from here", () => {
    // The open profile is the freelancer; the client is an SME in the same region that needs bookkeeping.
    const open = profile({type: "freelancer", region: "Crete", needs: ["office space"]});
    const r = clientReasons(open, partner(profile({id: "b", type: "sme", region: "Crete"}), {matched_needs: ["bookkeeping"]}));
    assert.deepEqual(r.offered, ["bookkeeping"]);   // never the open profile's own needs
    assert.equal(r.sameRegion, "Crete");
    assert.equal(r.otherType, "SME");
});

test("closeness labels change exactly at the exported thresholds", () => {
    assert.equal(closeness(CLOSENESS.veryClose), "Very close");
    assert.equal(closeness(CLOSENESS.veryClose - 0.001), "Close");
    assert.equal(closeness(CLOSENESS.close), "Close");
    assert.equal(closeness(CLOSENESS.close - 0.001), "Related");
});
