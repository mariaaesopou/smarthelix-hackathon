import type {ApiClient} from "./client";
import {httpClient} from "./httpClient";
import {mockClient} from "./mockClient";

// The real API (through vite's /api proxy). VITE_USE_MOCK=true switches to the mock data,
// e.g. to work on the UI without the Docker stack.
export const api: ApiClient = import.meta.env.VITE_USE_MOCK === "true" ? mockClient : httpClient;

export * from "./types";
export type {ApiClient} from "./client";
