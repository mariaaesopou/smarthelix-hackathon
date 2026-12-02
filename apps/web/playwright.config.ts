import {defineConfig, devices} from "@playwright/test";

// End-to-end tests against the running stack: the web app and the real API with the dev seed
// (`pnpm dev`, then `pnpm db:seed`). Run them with `pnpm --filter @smarthelix/web test:e2e`.
//
// E2E_BASE_URL points them at another address; PW_CHANNEL=chrome uses the installed Chrome
// instead of Playwright's own Chromium (`pnpm --filter @smarthelix/web exec playwright install chromium`).
export default defineConfig({
    testDir: "e2e",
    timeout: 30_000,
    // One dev stack (vite dev server, API, Postgres) serves every test: more browsers at once
    // only slow it down until the waits time out.
    workers: process.env.CI ? 1 : 2,
    expect: {timeout: 10_000},
    retries: process.env.CI ? 1 : 0,
    reporter: process.env.CI ? "github" : "list",
    use: {
        baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:5173",
        channel: process.env.PW_CHANNEL || undefined,
        trace: "retain-on-failure",
    },
    projects: [
        {name: "desktop", use: {...devices["Desktop Chrome"], viewport: {width: 1400, height: 900}}, testIgnore: /phone/},
        {name: "phone", use: {...devices["Pixel 7"]}, testMatch: /phone/},
    ],
});
