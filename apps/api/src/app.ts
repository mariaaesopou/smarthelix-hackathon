import swagger, { type FastifyDynamicSwaggerOptions } from "@fastify/swagger";
import swaggerUi from "@fastify/swagger-ui";
import Fastify, { type FastifyRequest, type FastifyServerOptions } from "fastify";
import type { JobQueue } from "./queue.ts";
import type { ProfileRepository } from "./repositories/profiles.ts";
import type { SyncRunRepository } from "./repositories/syncRuns.ts";
import { profileRoutes } from "./routes/profiles.ts";
import { syncRoutes } from "./routes/sync.ts";
import { registerSharedSchemas } from "./schemas.ts";
import { createProfileService } from "./services/profiles.ts";
import { createSyncService } from "./services/sync.ts";

export interface AppOptions {
  profiles: ProfileRepository;
  /** Enables /sync; it needs the database and the job queue, so fixture mode leaves it out. */
  sync?: { runs: SyncRunRepository; queue: JobQueue };
  /** Throws when a dependency is down; /health then answers 503. */
  checkHealth?: () => Promise<void>;
  logger?: FastifyServerOptions["logger"];
}

const status = (value: string) => ({
  type: "object",
  required: ["status"],
  properties: { status: { type: "string", const: value } },
}) as const;

const healthSchema = {
  summary: "Is the API up and can it reach the database",
  response: { 200: status("ok"), 503: status("unavailable") },
} as const;

/** The first path segment names the group a route is listed under in /docs. */
const TAGS: Record<string, string> = {
  profiles: "profiles", clusters: "profiles", analytics: "analytics", sync: "sync", health: "health",
};

/** Shared schemas a route uses, directly or through another schema; the pipeline's own are left out. */
function usedSchemas<T>(paths: unknown, all: Record<string, T>): Record<string, T> {
  const used: Record<string, T> = {};
  const pending = [JSON.stringify(paths)];
  for (let text = pending.pop(); text !== undefined; text = pending.pop()) {
    for (const [, name] of text.matchAll(/#\/components\/schemas\/([\w.-]+)/g)) {
      if (name in used || !(name in all)) continue;
      used[name] = all[name];
      pending.push(JSON.stringify(all[name]));
    }
  }
  return Object.fromEntries(Object.keys(used).sort().map((name) => [name, used[name]]));
}

/**
 * OpenAPI document of every route, built from the route schemas: the page is /docs, the
 * document itself /docs/json. Shared schemas appear under components.schemas by file name
 * without .json (profile-page.json is "profile-page").
 */
const OPENAPI: FastifyDynamicSwaggerOptions = {
  openapi: {
    openapi: "3.1.0",
    info: {
      title: "SmartHelix API",
      version: "1.0.0",
      description: "Search SMEs, young entrepreneurs and freelancers from several sources, " +
        "with similar profiles, potential partners and clusters from the Spark jobs. " +
        "Every body follows a schema in packages/shared.",
    },
    tags: [
      { name: "profiles", description: "Search, details, similar profiles, partners and clusters" },
      { name: "analytics", description: "Counts for charts" },
      { name: "sync", description: "Import from the sources" },
      { name: "health", description: "Liveness" },
    ],
  },
  refResolver: {
    buildLocalReference: (json, _baseUri, _fragment, i) =>
      typeof json.$id === "string" ? json.$id.replace(/\.json$/, "") : `def-${i}`,
  },
  transform: ({ schema, url }) => {
    const tag = TAGS[url.split("/")[1] ?? ""];
    return { schema: tag ? { ...schema, tags: [tag] } : schema, url };
  },
  transformObject: (doc) => {
    if (!("openapiObject" in doc)) return doc.swaggerObject;
    const api = doc.openapiObject;
    // The library types each OpenAPI version separately; only the schema map matters here.
    const components = api.components as { schemas?: Record<string, unknown> } | undefined;
    if (components?.schemas) components.schemas = usedSchemas(api.paths, components.schemas);
    return api;
  },
};

/**
 * Behind the web app the API is under /api (apps/web/vite.config.ts sends X-Forwarded-Prefix),
 * so the page's "Try it out" must call /api/profiles, not /profiles. Only a plain path is
 * accepted as the prefix.
 */
function withForwardedPrefix(spec: Readonly<Record<string, unknown>>, request: FastifyRequest) {
  const prefix = request.headers["x-forwarded-prefix"];
  return typeof prefix === "string" && /^\/[\w-]+(\/[\w-]+)*$/.test(prefix)
    ? { ...spec, servers: [{ url: prefix }] }
    : spec;
}

/** Builds the API without listening, so tests can call it with app.inject(). */
export async function buildApp({ profiles, sync, checkHealth, logger = false }: AppOptions) {
  const app = Fastify({ logger });
  registerSharedSchemas(app);
  // Before the routes, so every route below is in the OpenAPI document.
  await app.register(swagger, OPENAPI);
  await app.register(swaggerUi, { routePrefix: "/docs", transformSpecification: withForwardedPrefix });

  app.get("/health", { schema: healthSchema }, async (_request, reply) => {
    try {
      await checkHealth?.();
      return { status: "ok" };
    } catch {
      return reply.code(503).send({ status: "unavailable" });
    }
  });

  await app.register(profileRoutes(createProfileService(profiles)));
  if (sync) await app.register(syncRoutes(createSyncService(sync.runs, sync.queue)));
  return app;
}
