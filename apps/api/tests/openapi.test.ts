import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, describe, test } from "node:test";
import { buildApp } from "../src/app.ts";
import { buildOpenApiDocument, formatOpenApi, OPENAPI_FILE } from "../src/openapi.ts";
import { createFixtureProfileRepository } from "../src/repositories/fixtureProfiles.ts";

interface Operation {
  tags?: string[];
  responses: Record<string, unknown>;
}
interface Document {
  openapi: string;
  paths: Record<string, Record<string, Operation>>;
  components: { schemas: Record<string, unknown> };
}

describe("OpenAPI document", () => {
  let doc: Document;
  before(async () => {
    doc = (await buildOpenApiDocument()) as Document;
  });

  test("lists every route with its status codes and group", () => {
    const routes = Object.entries(doc.paths).flatMap(([path, ops]) =>
      Object.entries(ops).map(([method, op]) =>
        `${method.toUpperCase()} ${path} ${op.tags?.join(",")} ${Object.keys(op.responses).join(" ")}`));
    assert.deepEqual(routes.sort(), [
      "GET /analytics analytics 200",
      "GET /clusters profiles 200",
      "GET /health health 200 503",
      "GET /profiles profiles 200 400",
      "GET /profiles/{id} profiles 200 400 404",
      "GET /profiles/{id}/clients profiles 200 400 404",
      "GET /profiles/{id}/partners profiles 200 400 404",
      "GET /profiles/{id}/similar profiles 200 400 404",
      "GET /sync/runs/{id} sync 200 400 404",
      "POST /sync/{source} sync 202 400 404 409 422 503",
    ]);
  });

  test("every $ref points at a schema in the document, and only used schemas are kept", () => {
    const text = JSON.stringify(doc);
    const refs = new Set([...text.matchAll(/"\$ref":"#\/components\/schemas\/([^"]+)"/g)].map((m) => m[1]));
    assert.deepEqual([...refs].sort(), Object.keys(doc.components.schemas).sort());
    assert.ok(!("etl-job" in doc.components.schemas), "the pipeline's own schemas are not part of the API");
  });

  test("docs/openapi.json is up to date: run pnpm --filter @smarthelix/api openapi", () => {
    const saved = readFileSync(OPENAPI_FILE, "utf8").replace(/\r\n/g, "\n");
    assert.equal(saved, formatOpenApi(doc));
  });
});

describe("/docs", () => {
  const app = buildApp({ profiles: createFixtureProfileRepository() });
  after(async () => (await app).close());

  test("serves the Swagger UI page and the document it shows", async () => {
    const page = await (await app).inject("/docs/");
    assert.equal(page.statusCode, 200);
    assert.match(page.headers["content-type"] as string, /text\/html/);
    const json = await (await app).inject("/docs/json");
    assert.equal(json.statusCode, 200);
    assert.equal(json.json<Document>().openapi, "3.1.0");
  });

  test("behind the web app's /api proxy, Try it out calls /api", async () => {
    const servers = async (prefix?: string) => {
      const headers = prefix === undefined ? {} : { "x-forwarded-prefix": prefix };
      return (await (await app).inject({ url: "/docs/json", headers })).json<{ servers?: unknown }>().servers;
    };
    assert.deepEqual(await servers("/api"), [{ url: "/api" }]);
    assert.equal(await servers(), undefined, "called directly: the API's own root");
    assert.equal(await servers("https://evil.example"), undefined, "only a plain path is accepted");
  });
});
