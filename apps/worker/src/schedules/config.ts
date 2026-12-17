import { readFileSync } from "node:fs";

const constants = JSON.parse(readFileSync(new URL("../../../../packages/shared/constants.json", import.meta.url), "utf8"));
/** The sources with a connector (the API's /sync list); a schedule may only name these. */
export const SYNC_SOURCES: readonly string[] = constants.syncSources;

export type SyncMode = "full" | "incremental";

export interface ScheduleEntry {
  source: string;
  mode: SyncMode;
  /** Start a new run when the source's last run began at least this long ago. */
  everyMs: number;
}

export interface SchedulerConfig {
  entries: ScheduleEntry[];
  /** How often the scheduler looks at the database. */
  intervalMs: number;
  /**
   * A source whose last run failed is tried again after this long, or after its own
   * period if that is shorter. The queue already retried it three times by then.
   */
  retryFailedAfterMs: number;
}

const UNITS: Record<string, number> = { s: 1_000, m: 60_000, h: 3_600_000, d: 86_400_000 };
/** A shorter period would hammer a source, and the sync would not be finished before the next. */
export const MIN_EVERY_MS = 60_000;

/** "90s", "30m", "12h" or "7d" in milliseconds. */
export function parseDuration(text: string): number {
  const match = /^(\d+)\s*([smhd])$/.exec(text.trim());
  if (!match) throw new Error(`"${text}" is not a duration such as 30m, 12h or 7d`);
  return Number(match[1]) * (UNITS[match[2] as string] as number);
}

/**
 * "osm:incremental:1d,freelancer:full:7d": one `source:mode:every` per source, comma separated.
 * Anything unclear is an error, because a schedule that silently skips a source looks like one
 * that works.
 */
export function parseSchedule(text: string): ScheduleEntry[] {
  const entries: ScheduleEntry[] = [];
  for (const part of text.split(",")) {
    const fields = part.trim().split(":");
    if (fields.length !== 3) throw new Error(`"${part.trim()}" is not source:mode:every (for example osm:incremental:1d)`);
    const [source, mode, every] = fields.map((f) => f.trim()) as [string, string, string];
    if (!SYNC_SOURCES.includes(source)) {
      throw new Error(`"${source}" has no connector; choose from ${SYNC_SOURCES.join(", ")}`);
    }
    if (mode !== "full" && mode !== "incremental") throw new Error(`"${mode}" is not a sync mode (full or incremental)`);
    if (entries.some((e) => e.source === source)) throw new Error(`${source} is scheduled twice`);
    const everyMs = parseDuration(every);
    if (everyMs < MIN_EVERY_MS) throw new Error(`${source}: a period under 1 minute is not allowed (${every})`);
    entries.push({ source, mode, everyMs });
  }
  return entries;
}

/**
 * Off unless SYNC_SCHEDULE names at least one source: nothing then starts a sync by itself, so a
 * demo or a test never calls a live API (Freelancer.com, OpenStreetMap, ΓΕΜΗ) without being told to.
 * Returns null when off.
 */
export function schedulerConfigFromEnv(env: NodeJS.ProcessEnv = process.env): SchedulerConfig | null {
  const schedule = env.SYNC_SCHEDULE?.trim();
  if (!schedule) return null;
  const ms = (name: string, fallback: number) => {
    const raw = env[name]?.trim();
    const value = raw ? Number(raw) : fallback; // unset or empty (compose's ${X:-}): the default
    if (!Number.isFinite(value) || value <= 0) throw new Error(`${name} must be a positive number of milliseconds`);
    return value;
  };
  return {
    entries: parseSchedule(schedule),
    intervalMs: ms("SCHEDULER_INTERVAL_MS", 60_000),
    retryFailedAfterMs: ms("SCHEDULE_RETRY_FAILED_AFTER_MS", 3_600_000),
  };
}
