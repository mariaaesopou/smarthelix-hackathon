import { writeFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import { buildApp } from "./app.ts";
import type { JobQueue } from "./queue.ts";
import { createFixtureProfileRepository } from "./repositories/fixtureProfiles.ts";
import type { SyncRunRepository } from "./repositories/syncRuns.ts";

/** Where the OpenAPI document is kept in the repository, for the report and for review. */
export const OPENAPI_FILE = fileURLToPath(new URL("../../../docs/openapi.json", import.meta.url));

const unused = () => Promise.reject(new Error("not used while building the OpenAPI document"));

/**
 * The OpenAPI document of every route, the same one the running API serves at /docs/json.
 * It is built from the route schemas only, so it needs no database or Redis: fixtures stand in
 * for the profiles and a queue that is never called turns /sync on.
 */
export async function buildOpenApiDocument(): Promise<unknown> {
  const runs: SyncRunRepository = { sourceExists: unused, create: unused, findById: unused, markNotQueued: unused };
  const queue: JobQueue = { addEtl: unused, close: async () => {} };
  const app = await buildApp({ profiles: createFixtureProfileRepository(), sync: { runs, queue } });
  await app.ready();
  const document = app.swagger();
  await app.close();
  return document;
}

/** The file's exact text: two-space JSON and a final newline. */
export function formatOpenApi(document: unknown): string {
  return `${JSON.stringify(document, null, 2)}\n`;
}

// pnpm --filter @smarthelix/api openapi: rewrite docs/openapi.json after a route changes.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  writeFileSync(OPENAPI_FILE, formatOpenApi(await buildOpenApiDocument()));
  console.log(`wrote ${OPENAPI_FILE}`);
}
