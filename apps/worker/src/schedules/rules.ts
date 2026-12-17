/**
 * Which scheduled sources are due, as a pure function of the database state: no I/O, so every
 * case is unit-tested. scheduler.ts reads the state, calls dueEntries() and starts the runs.
 */
import type { ScheduleEntry } from "./config.js";

export interface SourceState {
  source: string;
  /** A run is queued, importing, or imported but not yet resolved (sync_runs status). */
  busy: boolean;
  /** Milliseconds since the source's most recent run was created, whatever its outcome; null if none. */
  sinceLastRunMs: number | null;
  /** Status of that most recent run. */
  lastStatus: string | null;
  /** How long the most recent successful run took; null if there is none yet. */
  lastDurationMs: number | null;
}

export interface Due {
  entry: ScheduleEntry;
  reason: string;
}

/**
 * A source is due when it is idle and its last run began at least `everyMs` ago (or it never ran).
 * After a failed run it is due after `min(everyMs, retryFailedAfterMs)`: the queue has already
 * retried the job, so a long wait would leave stale data, but trying every tick would hammer a
 * source that is down.
 *
 * Longest first: a queue with two lanes (the worker's etl concurrency) finishes soonest when the
 * slowest source starts first (the project's benchmark projects about half a minute saved per full
 * sync; that is a projection from a model checked on scaled-down runs, not a measurement).
 * A source with no run to measure goes first, because it is more likely slow than quick.
 */
export function dueEntries(entries: ScheduleEntry[], states: Map<string, SourceState>,
                           retryFailedAfterMs: number): Due[] {
  const due: Array<Due & { expectedMs: number | null }> = [];
  for (const entry of entries) {
    const s = states.get(entry.source);
    if (s?.busy) continue;
    if (!s || s.sinceLastRunMs === null) {
      due.push({ entry, reason: "never synced", expectedMs: s?.lastDurationMs ?? null });
      continue;
    }
    const failed = s.lastStatus === "failed";
    const wait = failed ? Math.min(entry.everyMs, retryFailedAfterMs) : entry.everyMs;
    if (s.sinceLastRunMs >= wait) {
      due.push({
        entry,
        reason: failed ? "the last run failed" : `the last run was ${Math.round(s.sinceLastRunMs / 60_000)} min ago`,
        expectedMs: s.lastDurationMs,
      });
    }
  }
  due.sort((a, b) => {
    if (a.expectedMs === null && b.expectedMs !== null) return -1;
    if (a.expectedMs !== null && b.expectedMs === null) return 1;
    return (b.expectedMs ?? 0) - (a.expectedMs ?? 0) || a.entry.source.localeCompare(b.entry.source);
  });
  return due.map(({ entry, reason }) => ({ entry, reason }));
}
