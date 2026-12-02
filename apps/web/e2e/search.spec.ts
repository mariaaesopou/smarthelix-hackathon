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
