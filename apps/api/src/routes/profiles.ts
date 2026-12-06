import type { FastifyInstance } from "fastify";
import { createProfileController } from "../controllers/profiles.ts";
import {
  DEFAULT_PER_PAGE, DEFAULT_RECOMMENDATIONS, MAX_FILTER_VALUES, MAX_PER_PAGE, MAX_RECOMMENDATIONS,
  type ProfileService,
} from "../services/profiles.ts";

const filterText = { type: "string", minLength: 1, maxLength: 200 } as const;
/**
 * One or more values, matching any of them: region=Crete&region=Attica. Fastify's
 * default coerceTypes "array" turns a single region=Crete into ["Crete"], so old
 * single-value requests keep working.
 */
const filterList = (what: string) => ({
  type: "array",
  items: filterText,
  minItems: 1,
  maxItems: MAX_FILTER_VALUES,
  description: `One or more ${what}; repeat the parameter to match any of them`,
}) as const;
const errorResponse = { $ref: "error.json#" } as const;

const listSchema = {
  summary: "Search profiles",
  querystring: {
    type: "object",
    properties: {
      q: { type: "string", maxLength: 200, description: "Words to find in name, skills, services and description (Greek or English)" },
      type: { type: "string", enum: ["sme", "young_entrepreneur", "freelancer"] },
      sector: filterList("sectors"),
      region: filterList("regions"),
      skill: filterText,
      source: filterList("sources"),
      cluster: {
        type: "array",
        items: { type: "integer", minimum: 0 },
        minItems: 1,
        maxItems: MAX_FILTER_VALUES,
        description: "One or more cluster ids of the current clustering run (GET /clusters); repeat to match any of them",
      },
      page: { type: "integer", minimum: 1, default: 1 },
      per_page: { type: "integer", minimum: 1, maximum: MAX_PER_PAGE, default: DEFAULT_PER_PAGE },
    },
  },
  response: { 200: { $ref: "profile-page.json#" }, 400: errorResponse },
} as const;

const clustersSchema = {
  summary: "Clusters of the current clustering run, with their labels and sizes",
  response: { 200: { type: "array", items: { $ref: "cluster.json#" } } },
} as const;

const analyticsSchema = {
  summary: "Live profiles counted per source, type, sector and region",
  description: "Merged and deleted profiles are not counted. A profile merged from two sources counts " +
    "once in each source. Each list is ordered by count, largest first; value null counts the " +
    "profiles where that field is empty.",
  response: { 200: { $ref: "analytics.json#" } },
} as const;

const idParams = {
  type: "object",
  required: ["id"],
  properties: { id: { type: "string", format: "uuid" } },
} as const;

const getSchema = {
  summary: "Get one profile",
  params: idParams,
  response: { 200: { $ref: "profile.json#" }, 400: errorResponse, 404: errorResponse },
} as const;

const recommendationSchema = (summary: string) => ({
  summary,
  params: idParams,
  querystring: {
    type: "object",
    properties: {
      limit: { type: "integer", minimum: 1, maximum: MAX_RECOMMENDATIONS, default: DEFAULT_RECOMMENDATIONS },
    },
  },
  response: {
    200: { type: "array", items: { $ref: "recommendation.json#" } },
    400: errorResponse,
    404: errorResponse,
  },
} as const);

export function profileRoutes(service: ProfileService) {
  const controller = createProfileController(service);
  return async function register(app: FastifyInstance) {
    app.get("/profiles", { schema: listSchema }, controller.list);
    app.get("/profiles/:id", { schema: getSchema }, controller.get);
    app.get("/profiles/:id/similar",
      { schema: recommendationSchema("Similar profiles, from the current similarity run") },
      controller.similar);
    app.get("/profiles/:id/partners",
      { schema: recommendationSchema("Potential partners, from the current matching run") },
      controller.partners);
    app.get("/profiles/:id/clients",
      { schema: recommendationSchema("Potential clients: the profiles that list this one among their potential partners") },
      controller.clients);
    app.get("/clusters", { schema: clustersSchema }, controller.clusters);
    app.get("/analytics", { schema: analyticsSchema }, controller.analytics);
  };
}
