import {expect, test} from "@playwright/test";

// The same path on a phone: the profile opens as a full-screen sheet and "Results" leads back.
test("on a phone, search and open a profile in the sheet", async ({page, request}) => {
    const {total} = (await (await request.get("/api/profiles?q=software&per_page=1")).json()) as {total: number};
    expect(total, "the seed has software profiles").toBeGreaterThan(0);

    await page.goto("/");
    await page.getByRole("searchbox").fill("software");
    await page.getByRole("searchbox").press("Enter");
    await expect(page).toHaveURL(/\?q=software$/);
    // The previous results stay on screen, dimmed, until the new ones arrive: the API's total
    // shows once they have.
    await expect(page.locator(".results-count")).toHaveText(`${total.toLocaleString("en-US")} ${total === 1 ? "profile" : "profiles"} found`);

    const card = page.locator(".profile-card").first();
    const name = (await card.locator(".profile-card-name").textContent())!.trim();
    await card.getByRole("link", {name: `View details for ${name}`}).tap();

    const sheet = page.getByRole("dialog", {name: "Profile"});
    await expect(sheet.getByRole("heading", {level: 1})).toHaveText(name);
    // The page behind the sheet is out of reach while it is open.
    await expect(page.locator(".search-top")).toHaveAttribute("inert", "");

    await sheet.getByRole("link", {name: "Results"}).tap();
    await expect(page).toHaveURL(/\/\?q=software$/);
    await expect(sheet).toHaveCount(0);
    await expect(page.locator("[inert]")).toHaveCount(0);
});
