import assert from "node:assert/strict";
import { after, before, describe, test } from "node:test";
import type { Cluster, ProfilePage, Recommendation } from "@smarthelix/shared/generated";
import { buildApp } from "../src/app.ts";
import data from "../src/repositories/fixtures/profiles.json" with { type: "json" };
import { createFixtureProfileRepository } from "../src/repositories/fixtureProfiles.ts";
import { assertMatches } from "./helpers.ts";

const BAKERY = "b0000000-0000-4000-8000-000000000001";
const WEB_STUDIO = "b0000000-0000-4000-8000-000000000003";
const UX_DESIGNER = "b0000000-0000-4000-8000-000000000004";
const MERGED = "b0000000-0000-4000-8000-0000000000ff";

describe("profiles API on fixtures", () => {
  let app: Awaited<ReturnType<typeof buildApp>>;
  before(async () => {
    app = await buildApp({ profiles: createFixtureProfileRepository() });
  });
  after(() => app.close());

  const page = async (url: string) => {
    const res = await app.inject(url);
    assert.equal(res.statusCode, 200, res.body);
    const body = res.json<ProfilePage>();
    assertMatches("profile-page.json", body);
    return body;
  };

  test("every fixture profile matches profile.json", () => {
    for (const profile of data.profiles) assertMatches("profile.json", profile);
  });

  test("lists the most complete profiles first, then by name, with defaults", async () => {
    const body = await page("/profiles");
    assert.equal(body.page, 1);
    assert.equal(body.per_page, 20);
    assert.equal(body.total, 4);
    // Demo Web Studio is the only one with a website (5 of 6); the other three tie at 4.
    assert.deepEqual(body.items.map((p) => p.name),
      ["Demo Web Studio", "AgroSense Demo", "Demo UX Designer", "Αρτοποιείο Παράδειγμα"]);
  });

  test("search ignores case and Greek accents", async () => {
    assert.deepEqual((await page("/profiles?q=ΣΧΕΔΙΑΣΜΟΣ")).items.map((p) => p.id), [WEB_STUDIO]);
    assert.deepEqual((await page("/profiles?q=ψωμι")).items.map((p) => p.id), [BAKERY]);
  });

  test("filters combine", async () => {
    const body = await page("/profiles?type=freelancer&region=Attica");
    assert.deepEqual(body.items.map((p) => p.id), [WEB_STUDIO]);
    assert.equal((await page("/profiles?source=source_b")).total, 2);
    assert.equal((await page("/profiles?skill=React")).total, 1);
  });

  test("a repeated filter matches any of its values", async () => {
    assert.equal((await page("/profiles?region=Attica")).total, 2);
    assert.equal((await page("/profiles?region=Attica&region=Crete")).total, 3);
    assert.equal((await page("/profiles?sector=food&sector=agritech")).total, 2);
    assert.equal((await page("/profiles?source=source_a&source=source_b")).total, 4);
    // Still combined with the other filters.
    assert.equal((await page("/profiles?type=freelancer&region=Attica&region=Thessaly")).total, 1);
  });

  test("cluster filter: one or several cluster ids", async () => {
    assert.deepEqual((await page("/profiles?cluster=1")).items.map((p) => p.id), [BAKERY]);
    assert.equal((await page("/profiles?cluster=0&cluster=1")).total, 2);
    assert.equal((await page("/profiles?cluster=9")).total, 0);
    assert.equal((await app.inject("/profiles?cluster=food")).statusCode, 400);
  });

  test("GET /clusters lists the clusters with their sizes", async () => {
    const res = await app.inject("/clusters");
    assert.equal(res.statusCode, 200, res.body);
    const clusters = res.json<Cluster[]>();
    for (const c of clusters) assertMatches("cluster.json", c);
    assert.deepEqual(clusters, [
      { id: 0, label: "software", size: 1 },
      { id: 1, label: "food", size: 1 },
      { id: 2, label: "agritech", size: 1 },
    ]);
  });

  test("GET /analytics counts the profiles per source, type, sector and region", async () => {
    const res = await app.inject("/analytics");
    assert.equal(res.statusCode, 200, res.body);
    const body = res.json();
    assertMatches("analytics.json", body);
    assert.deepEqual(body, {
      total: 4,
      by_source: [{ value: "source_a", count: 2 }, { value: "source_b", count: 2 }],
      by_type: [{ value: "freelancer", count: 2 }, { value: "sme", count: 1 }, { value: "young_entrepreneur", count: 1 }],
      by_sector: [{ value: "software", count: 2 }, { value: "agritech", count: 1 }, { value: "food", count: 1 }],
      by_region: [{ value: "Attica", count: 2 }, { value: "Crete", count: 1 }, { value: "Thessaly", count: 1 }],
    });
  });

  test("too many values for one filter is a 400", async () => {
    const many = Array.from({ length: 21 }, (_, i) => `region=R${i}`).join("&");
    assert.equal((await app.inject(`/profiles?${many}`)).statusCode, 400);
  });

  test("pages", async () => {
    const second = await page("/profiles?per_page=3&page=2");
    assert.equal(second.items.length, 1);
    assert.equal(second.total, 4);
  });

  test("rejects bad query values with the error shape", async () => {
    for (const url of ["/profiles?per_page=101", "/profiles?page=0", "/profiles?type=company", "/profiles?page=60"]) {
      const res = await app.inject(url);
      assert.equal(res.statusCode, 400, url);
      assertMatches("error.json", res.json());
    }
  });

  test("returns one profile", async () => {
    const res = await app.inject(`/profiles/${BAKERY}`);
    assert.equal(res.statusCode, 200);
    assertMatches("profile.json", res.json());
    assert.equal(res.json().cluster.label, "food");
  });

  test("redirects a merged id to the survivor with 307 and a relative Location", async () => {
    const res = await app.inject(`/profiles/${MERGED}`);
    assert.equal(res.statusCode, 307);
    assert.equal(res.headers.location, WEB_STUDIO);
  });

  test("404 for an unknown id and 400 for a malformed one", async () => {
    const missing = await app.inject("/profiles/00000000-0000-4000-8000-000000000000");
    assert.equal(missing.statusCode, 404);
    assertMatches("error.json", missing.json());
    const bad = await app.inject("/profiles/not-a-uuid");
    assert.equal(bad.statusCode, 400);
    assertMatches("error.json", bad.json());
  });

  const recommendations = async (url: string) => {
    const res = await app.inject(url);
    assert.equal(res.statusCode, 200, res.body);
    const items = res.json<Recommendation[]>();
    for (const item of items) assertMatches("recommendation.json", item);
    return items;
  };

  test("similar applies rule 21: survivor, no self, no duplicate, no unknown target", async () => {
    // The hand-made list holds the profile itself, a merged id, the survivor again and
    // an unknown id; only the survivor (at its best rank) and AgroSense remain.
    const items = await recommendations(`/profiles/${BAKERY}/similar`);
    assert.deepEqual(items.map((r) => [r.rank, r.profile.id, r.score]),
      [[1, WEB_STUDIO, 0.42], [2, "b0000000-0000-4000-8000-000000000002", 0.12]]);
    assert.ok(items.every((r) => r.matched_needs.length === 0 && r.inferred_from.length === 0));
  });

  test("partners explain which needs they cover", async () => {
    const [first] = await recommendations(`/profiles/${BAKERY}/partners`);
    assert.equal(first.profile.id, WEB_STUDIO);
    assert.deepEqual(first.matched_needs, ["web development"]);
    assert.deepEqual(first.inferred_from, []);     // the bakery states this need itself
  });

  test("partners found through a guessed need say which rules guessed it", async () => {
    // AgroSense states no needs and lists no website, so the need is a rule's guess.
    const [first] = await recommendations("/profiles/b0000000-0000-4000-8000-000000000002/partners");
    assert.equal(first.profile.id, WEB_STUDIO);
    assert.deepEqual(first.matched_needs, ["website development"]);
    assert.deepEqual(first.inferred_from, ["no website listed"]);
  });

  test("clients are the profiles that list this one as a partner, best score first", async () => {
    // The UX designer lists the merged id, so it counts as the web studio's client too.
    const items = await recommendations(`/profiles/${WEB_STUDIO}/clients`);
    assert.deepEqual(items.map((r) => [r.rank, r.profile.id, r.score, r.matched_needs, r.inferred_from]), [
      [1, BAKERY, 1, ["web development"], []],
      [2, UX_DESIGNER, 1, ["web development"], []],
      [3, "b0000000-0000-4000-8000-000000000002", 0.5, ["website development"], ["no website listed"]],
    ]);
    assert.equal((await recommendations(`/profiles/${WEB_STUDIO}/clients?limit=1`)).length, 1);
    assert.deepEqual(await recommendations(`/profiles/${BAKERY}/clients`), []);
    const merged = await app.inject(`/profiles/${MERGED}/clients`);
    assert.equal(merged.statusCode, 307);
    assert.equal(merged.headers.location, `../${WEB_STUDIO}/clients`);
  });

  test("limit caps the list; no rows gives an empty list", async () => {
    assert.equal((await recommendations(`/profiles/${BAKERY}/similar?limit=1`)).length, 1);
    assert.deepEqual(await recommendations(`/profiles/${WEB_STUDIO}/partners`), []);
    assert.equal((await app.inject(`/profiles/${BAKERY}/similar?limit=21`)).statusCode, 400);
  });

  test("recommendations of a merged id redirect; unknown ids are 404", async () => {
    const res = await app.inject(`/profiles/${MERGED}/partners`);
    assert.equal(res.statusCode, 307);
    assert.equal(res.headers.location, `../${WEB_STUDIO}/partners`);
    const missing = await app.inject("/profiles/00000000-0000-4000-8000-000000000000/similar");
    assert.equal(missing.statusCode, 404);
    assertMatches("error.json", missing.json());
  });
});
