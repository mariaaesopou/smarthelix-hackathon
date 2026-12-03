import type {ApiClient} from "./client";
import {httpClient} from "./httpClient";

// The real API, through vite's /api proxy (vite.config.ts). Run the Docker stack first.
export const api: ApiClient = httpClient;

export * from "./types";
export type {ApiClient} from "./client";
