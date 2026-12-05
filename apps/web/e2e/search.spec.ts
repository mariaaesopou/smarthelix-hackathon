import {expect, test} from "@playwright/test";

// Search, then open a profile from the results: the main path through the site, on the real
// API. The expected numbers come from the API itself, so the test does not depend on the seed.
test("search, then open a profile from the results", async ({page, request}) => {
    const api = await request.get("/api/profiles?q=consulting&per_page=1");
    expect(api.ok()).toBeTruthy();
    const {total} = (await api.json()) as {total: number};
    expect(total, "the seed has consulting profiles").toBeGreaterThan(0);

    await page.goto("/");
    await expect(page.locator(".results-count")).toContainText("profiles found");

    await page.getByRole("searchbox").fill("consulting");
    await page.getByRole("button", {name: "Search", exact: true}).click();
    await expect(page).toHaveURL(/\?q=consulting$/);
    // The page shows the same total as the API.
    await expect(page.locator(".results-count")).toHaveText(`${total.toLocaleString("en-US")} ${total === 1 ? "profile" : "profiles"} found`);

    const card = page.locator(".profile-card").first();
    const name = (await card.locator(".profile-card-name").textContent())!.trim();
    await card.getByRole("link", {name: `View details for ${name}`}).click();

    // The profile opens beside the list, with its own address.
    await expect(page).toHaveURL(/\/profiles\/[0-9a-f-]{36}\?q=consulting$/);
    const detail = page.locator(".browse-side");
    await expect(detail.getByRole("heading", {level: 1})).toHaveText(name);
    await expect(detail.locator(".detail-description")).not.toBeEmpty();
    // At least one link to the listing on the platform it came from.
    const original = detail.getByRole("link", {name: /^View on .+ ↗$/}).first();
    await expect(original).toHaveAttribute("href", /^https?:\/\//);
    await expect(detail.getByRole("heading", {name: "Similar profiles"})).toBeVisible();
    await expect(detail.getByRole("heading", {name: "Potential partners"})).toBeVisible();

    // Closing it goes back to the same search.
    await detail.getByRole("link", {name: "Close profile"}).click();
    await expect(page).toHaveURL(/\/\?q=consulting$/);
    await expect(page.locator(".browse-side")).toHaveCount(0);
});

test("opening a profile address directly shows that profile", async ({page, request}) => {
    const api = await request.get("/api/profiles?per_page=1");
    const {items} = (await api.json()) as {items: {id: string; name: string}[]};

    await page.goto(`/profiles/${items[0].id}`);
    await expect(page.locator(".browse-side").getByRole("heading", {level: 1})).toHaveText(items[0].name);
});

// The score of a similar profile opens a window that explains it, and loads the other profile
// in full on the way (the list row has no services, which the comparison needs).
test("a similarity score opens a window that explains it", async ({page, request}) => {
    // The first of a few consulting profiles that has similar ones (thin live profiles may have none).
    const list = await request.get("/api/profiles?q=consulting&per_page=20");
    let open: {id: string} | undefined;
    let similar: {profile: {id: string}}[] = [];
    for (const item of ((await list.json()) as {items: {id: string}[]}).items) {
        similar = (await (await request.get(`/api/profiles/${item.id}/similar`)).json()) as typeof similar;
        if (similar.length > 0) {
            open = item;
            break;
        }
    }
    if (!open) throw new Error("no consulting profile among the first 20 has similar profiles");

    await page.goto(`/profiles/${open.id}`);
    const panel = page.locator(".similar").filter({has: page.getByRole("heading", {name: "Similar profiles"})});
    const score = panel.locator(".similar-score").first();
    await expect(score).toHaveText(/^(Very close|Close|Related)$/);

    const full = page.waitForRequest((r) => r.url().endsWith(`/api/profiles/${similar[0].profile.id}`));
    await score.click();
    const why = page.getByRole("dialog", {name: /^Why /});
    await expect(why).toBeVisible();
    await expect(why).toContainText(/\d+% text similarity/);
    await expect(why).toContainText("A guide, not the exact sum");
    await full;
    // Pressing the score does not open the profile behind it.
    await expect(page).toHaveURL(new RegExp(`/profiles/${open.id}$`));

    await page.keyboard.press("Escape");
    await expect(why).toBeHidden();
});
