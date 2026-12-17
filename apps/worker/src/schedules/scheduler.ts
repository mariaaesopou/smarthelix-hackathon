import type { Queue } from "bullmq";
import type pg from "pg";
import type { EtlJobData } from "../queues/index.js";
import type { SchedulerConfig, ScheduleEntry } from "./config.js";
import { dueEntries, type SourceState } from "./rules.js";

/**
 * The scheduler: on a timer, from the database state alone, start a sync for every scheduled
 * source that is due (rules.ts). It is the same thing as `POST /sync/{source}` done on a clock:
 * the sync_runs row first, then the etl job with that row's id (architecture rule 8), so the
 * connector continues the row and the sweep can repair it if the job is lost.
 *
 * Like the sweep, the database is the source of truth (Redis may be empty after a restart, and a
 * restarted worker must not run every source again), and every pass is safe to repeat: a source
 * with a run still active is never started twice, because the one-active-run index
 * (sync_runs_one_active) refuses a second row.
 *
 * Off unless SYNC_SCHEDULE is set (config.ts), so nothing calls a live API unasked.
 */

export type Db = Pick<pg.Pool, "query">;

export interface SchedulerDeps {
  db: Db;
  etl: Queue<EtlJobData>;
  config: SchedulerConfig;
}

export interface StartedRun {
  source: string;
  mode: string;
  runId: string;
  reason: string;
}

export interface SchedulerReport {
  started: StartedRun[];
  /** Sources that were due but could not be started, with the reason. */
  problems: string[];
}

/** busy includes etl_done: an import still waiting for its resolution is not finished. */
const STATE_SQL = `
SELECT s.source,
       EXISTS (SELECT 1 FROM sync_runs r WHERE r.source = s.source
               AND r.status IN ('queued', 'etl_running', 'etl_done')) AS busy,
       (SELECT extract(epoch FROM now() - r.created_at) * 1000 FROM sync_runs r
         WHERE r.source = s.source ORDER BY r.created_at DESC LIMIT 1) AS since_ms,
       (SELECT r.status FROM sync_runs r
         WHERE r.source = s.source ORDER BY r.created_at DESC LIMIT 1) AS last_status,
       (SELECT extract(epoch FROM r.finished_at - r.started_at) * 1000 FROM sync_runs r
         WHERE r.source = s.source AND r.status = 'resolved'
           AND r.finished_at IS NOT NULL AND r.started_at IS NOT NULL
         ORDER BY r.finished_at DESC LIMIT 1) AS last_ms
FROM unnest($1::text[]) AS s(source)`;

/**
 * The statement POST /sync uses (apps/api/src/repositories/syncRuns.ts): the conflict target is
 * the partial unique index, so a source with an active run inserts nothing instead of failing.
 * A test in scheduler.test.ts keeps the two in step.
 */
export const INSERT_RUN_SQL = `INSERT INTO sync_runs (source, mode) VALUES ($1, $2)
         ON CONFLICT (source) WHERE status IN ('queued', 'etl_running') DO NOTHING
         RETURNING id`;

interface StateRow {
  source: string;
  busy: boolean;
  since_ms: string | number | null;
  last_status: string | null;
  last_ms: string | number | null;
}

async function readStates(db: Db, entries: ScheduleEntry[]): Promise<Map<string, SourceState>> {
  const { rows } = await db.query<StateRow>(STATE_SQL, [entries.map((e) => e.source)]);
  const num = (v: string | number | null) => (v === null ? null : Number(v));
  return new Map(rows.map((r) => [r.source, {
    source: r.source, busy: r.busy, sinceLastRunMs: num(r.since_ms),
    lastStatus: r.last_status, lastDurationMs: num(r.last_ms),
  }]));
}

/** One pass: start what is due, longest first, and report what happened. */
export async function runSchedulerOnce(d: SchedulerDeps): Promise<SchedulerReport> {
  const report: SchedulerReport = { started: [], problems: [] };
  const states = await readStates(d.db, d.config.entries);
  for (const { entry, reason } of dueEntries(d.config.entries, states, d.config.retryFailedAfterMs)) {
    try {
      const { rows } = await d.db.query<{ id: string }>(INSERT_RUN_SQL, [entry.source, entry.mode]);
      const run = rows[0];
      if (!run) continue; // another run became active since the state was read: nothing to do
      try {
        await d.etl.add("etl", { syncRunId: run.id, source: entry.source, mode: entry.mode }, { jobId: run.id });
      } catch (err) {
        // Not queued: close the row at once, so it does not block the source until the sweep repairs it.
        // That row counts as the source's last run, so a Redis outage delays the source by the retry
        // delay (1 h by default) instead of leaving a failed row every pass while Redis is down.
        await d.db.query(
          "UPDATE sync_runs SET status = 'failed', error_code = 'queue_unavailable', finished_at = now()"
          + " WHERE id = $1 AND status = 'queued'", [run.id]);
        report.problems.push(`${entry.source}: the job could not be queued (${(err as Error).message})`);
        continue;
      }
      report.started.push({ source: entry.source, mode: entry.mode, runId: run.id, reason });
    } catch (err) {
      report.problems.push(`${entry.source}: ${(err as Error).message}`);
    }
  }
  return report;
}

export function startScheduler(d: SchedulerDeps, log: (msg: string) => void = console.log,
                               stopWaitMs = 5_000): { stop(): Promise<void> } {
  let stopped = false;
  let timer: NodeJS.Timeout | undefined;
  let lastProblem = "";

  const pass = async (): Promise<void> => {
    try {
      const report = await runSchedulerOnce(d);
      for (const s of report.started) log(`scheduler: started ${s.source} (${s.mode}), run ${s.runId}: ${s.reason}`);
      const problem = report.problems.join("; ");
      if (problem && problem !== lastProblem) log(`scheduler: ${problem}`); // the same problem is logged once
      lastProblem = problem;
    } catch (err) {
      const msg = `pass failed: ${(err as Error).message}`; // the next pass simply tries again
      if (msg !== lastProblem) log(`scheduler: ${msg}`);
      lastProblem = msg;
    }
    if (!stopped) timer = setTimeout(() => void (running = pass()), d.config.intervalMs);
  };
  let running = pass();

  return {
    async stop() {
      stopped = true;
      clearTimeout(timer);
      let giveUp: NodeJS.Timeout | undefined;
      await Promise.race([running, new Promise<void>((r) => { giveUp = setTimeout(r, stopWaitMs); })]);
      clearTimeout(giveUp);
    },
  };
}
