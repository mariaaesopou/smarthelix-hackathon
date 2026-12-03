import { readFileSync } from "node:fs";
import type { Queue } from "bullmq";
import type pg from "pg";
import type { EtlJobData, MlJobData } from "../queues/index.js";
import { decide, type DebounceConfig, type Decision, type SweepState } from "./rules.js";

/**
 * The sweep (architecture rules 9 and 11): every 30 s, from the database state alone,
 *
 *   1. repair  an import or ML batch the database calls active but whose BullMQ job is gone
 *              (Redis lost it) is queued again; a job that failed is retried once (imports)
 *              or its row is closed, so nothing stays "active" forever and blocks the rest;
 *   2. debounce when the profiles changed after the current ML results, create ONE ml_batches row
 *              and queue the `ml` job for it, but only once nothing changed for 60 s, no import,
 *              resolution or ML is active, and fewer than 3 batches tried this data_version.
 *              Dirty for 10 minutes, it stops waiting for quiet or imports.
 *
 * The database is the source of truth (Redis may be empty after a restart), and every step is
 * safe to repeat: a second pass finds the batch it created and waits.
 *
 * Work started by hand (`pnpm etl:a`, `python -m pipeline ml`) has no BullMQ job, so "no job" alone
 * never means "lost": an import names its database connection after its run (pg_stat_activity),
 * an ML run holds the K_ML advisory lock, and the sweep leaves anything still alive alone.
 */

const constants = JSON.parse(readFileSync(new URL("../../../../packages/shared/constants.json", import.meta.url), "utf8"));
/** The kinds the ml job computes; a test checks the Python side runs the same list. */
export const ML_KINDS: string[] = constants.mlKinds;

/** Job name of a job the sweep queued again; a repaired import that fails again is given up. */
export const REPAIR_JOB = "repair";
/** An import's database connection is named this plus its sync_runs id while the process lives. */
export const ETL_CONNECTION_PREFIX: string = constants.etlConnectionPrefix;
export const K_ML: number = constants.advisoryLocks.K_ML;

export type Db = Pick<pg.Pool, "query">;

export interface SweepConfig extends DebounceConfig {
  intervalMs: number;
  /** Rows younger than this are left alone: their job may simply not have been added yet. */
  repairAfterMs: number;
}

/** Defaults are the architecture's numbers; env overrides keep a live demo short. */
export function sweepConfigFromEnv(env: NodeJS.ProcessEnv = process.env): SweepConfig {
  const ms = (name: string, fallback: number) => {
    const raw = env[name]?.trim();
    const value = raw ? Number(raw) : fallback; // unset or empty (compose's ${X:-}): the default
    if (!Number.isFinite(value) || value <= 0) throw new Error(`${name} must be a positive number of milliseconds`);
    return value;
  };
  return {
    intervalMs: ms("SWEEP_INTERVAL_MS", 30_000),
    quietMs: ms("ML_QUIET_MS", 60_000),
    maxWaitMs: ms("ML_MAX_WAIT_MS", 10 * 60_000),
    maxAttempts: 3,
    repairAfterMs: ms("SWEEP_REPAIR_AFTER_MS", 2 * 60_000),
  };
}

export interface SweepDeps {
  db: Db;
  etl: Queue<EtlJobData>;
  ml: Queue<MlJobData>;
  config: SweepConfig;
}

export interface SweepReport {
  decision: Decision;
  /** The batch created by this pass, if any. */
  batchId?: string;
  /** Human-readable notes about repaired or closed rows. */
  repairs: string[];
}

const STATE_SQL = `
SELECT ps.data_version::bigint AS data_version,
       extract(epoch FROM now() - ps.last_change_at)::float8 AS quiet_s,
       extract(epoch FROM now() - ps.dirty_since)::float8 AS dirty_s,
       (SELECT count(*) FROM profiles WHERE deleted_at IS NULL AND merged_into IS NULL)::int AS live_profiles,
       (SELECT count(*) FROM sync_runs WHERE status IN ('queued', 'etl_running'))::int AS etl_active,
       (SELECT count(*) FROM sync_runs WHERE status = 'etl_done')::int AS resolution_active,
       (SELECT count(*) FROM ml_batches WHERE status IN ('queued', 'running'))::int AS ml_active,
       (SELECT count(*) FROM ml_batches WHERE data_version = ps.data_version)::int AS attempts,
       ARRAY(SELECT k FROM unnest($1::text[]) AS k
             WHERE NOT EXISTS (SELECT 1 FROM ml_current c JOIN ml_runs r ON r.id = c.run_id
                               WHERE c.kind = k AND r.data_version >= ps.data_version)) AS stale_kinds
FROM pipeline_state ps`;

/**
 * Resolution counts as running for as long as any import sits at etl_done: one whose process died
 * there is queued again by repair() (or closed after a second failure), so it never waits forever.
 */
export async function readState(db: Db): Promise<SweepState> {
  const { rows } = await db.query(STATE_SQL, [ML_KINDS]);
  const r = rows[0];
  const num = (v: unknown) => (v === null ? null : Number(v));
  return {
    dataVersion: Number(r.data_version),
    quietS: num(r.quiet_s),
    dirtyS: num(r.dirty_s),
    liveProfiles: r.live_profiles,
    etlActive: r.etl_active,
    resolutionActive: r.resolution_active,
    mlActive: r.ml_active,
    attempts: r.attempts,
    staleKinds: r.stale_kinds,
  };
}

async function jobState(queue: Queue, id: string) {
  const job = await queue.getJob(id);
  return { job, state: job ? await job.getState() : "missing" };
}

/** sync_runs ids whose import process is connected right now, queued or started by hand. */
async function liveImports(db: Db): Promise<Set<string>> {
  const { rows } = await db.query<{ name: string }>(
    "SELECT application_name AS name FROM pg_stat_activity WHERE starts_with(application_name, $1)",
    [ETL_CONNECTION_PREFIX]);
  return new Set(rows.map((r) => r.name.slice(ETL_CONNECTION_PREFIX.length)));
}

/** True while an ML job runs, queued or by hand: it holds K_ML for its whole life. */
async function mlRunAlive(db: Db): Promise<boolean> {
  const { rows } = await db.query<{ held: boolean }>(
    `SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted
                    AND classid = 0 AND objid = $1 AND objsubid = 1) AS held`, [K_ML]);
  return rows[0].held;
}

/** Rule 9: queue again the work the database calls active but Redis has lost or failed. */
async function repair(d: SweepDeps): Promise<string[]> {
  const notes: string[] = [];
  const graceS = d.config.repairAfterMs / 1000;

  // etl_done is included: a process that died while resolving leaves the run there, and the
  // retry re-imports cheaply (unchanged records are skipped by hash) and resolves to the end.
  // superseded: a newer import of the same source is queued or running. Only one may be active
  // per source (sync_runs_one_active), so re-queuing an etl_done run would only collide with it;
  // and resolution resolves every pending record, so the newer run finishes this one's work too.
  const imports = await d.db.query<{ id: string; source: string; mode: EtlJobData["mode"]; status: string; superseded: boolean }>(
    `SELECT r.id::text, r.source, r.mode, r.status,
            EXISTS (SELECT 1 FROM sync_runs n WHERE n.source = r.source AND n.id <> r.id
                    AND n.status IN ('queued', 'etl_running')) AS superseded
     FROM sync_runs r
     WHERE r.status IN ('queued', 'etl_running', 'etl_done') AND r.created_at < now() - make_interval(secs => $1)
     ORDER BY r.created_at`, [graceS]);
  const alive = imports.rows.length ? await liveImports(d.db) : new Set<string>();
  for (const run of imports.rows) {
    if (alive.has(run.id)) continue; // still importing or resolving, with or without a job
    if (run.status === "etl_done" && run.superseded) {
      await d.db.query(
        `UPDATE sync_runs SET status = 'failed', error_code = 'superseded', finished_at = now()
         WHERE id = $1 AND status = 'etl_done'`, [run.id]);
      notes.push(`import ${run.id} (${run.source}) died while resolving; a newer import resolves it: closed`);
      continue;
    }
    const { job, state } = await jobState(d.etl, run.id);
    // The import may have finished between reading its row and checking its job (its job is
    // then "completed" for a healthy reason): re-read the row, and leave a closed run alone.
    const now = await d.db.query<{ status: string }>("SELECT status FROM sync_runs WHERE id = $1", [run.id]);
    if (!["queued", "etl_running", "etl_done"].includes(now.rows[0]?.status ?? "")) continue;
    const data: EtlJobData = { syncRunId: run.id, source: run.source, mode: run.mode };
    // A job that ended (failed, or completed without closing its row) left the row active.
    const ended = state === "failed" || state === "completed";
    if (state === "missing" || state === "unknown") {
      await d.etl.add(REPAIR_JOB, data, { jobId: run.id, attempts: 1 });
      notes.push(`import ${run.id} (${run.source}) had no job: queued again`);
    } else if (ended && job?.name !== REPAIR_JOB) {
      // The id is taken while the ended job is kept, so remove it before adding the retry.
      await job!.remove();
      await d.etl.add(REPAIR_JOB, data, { jobId: run.id, attempts: 1 }); // retried once: one attempt
      notes.push(`import ${run.id} (${run.source}) ended its job (${state}) without closing its run: retried once`);
    } else if (ended) {
      await d.db.query(
        `UPDATE sync_runs SET status = 'failed', error_code = 'job_lost', finished_at = now()
         WHERE id = $1 AND status IN ('queued', 'etl_running', 'etl_done')`, [run.id]);
      notes.push(`import ${run.id} (${run.source}) failed again after a repair: closed`);
    }
  }

  const batches = await d.db.query<{ id: string }>(
    `SELECT id::text FROM ml_batches
     WHERE status IN ('queued', 'running') AND created_at < now() - make_interval(secs => $1)`, [graceS]);
  // A live ML run (a by-hand one has no job at all) owns the batches; touch none of them.
  if (batches.rows.length && await mlRunAlive(d.db)) return notes;
  for (const batch of batches.rows) {
    const { state } = await jobState(d.ml, batch.id);
    if (state === "missing" || state === "unknown") {
      await d.ml.add(REPAIR_JOB, { batchId: batch.id }, { jobId: batch.id });
      notes.push(`ML batch ${batch.id} had no job: queued again`);
    } else if (state === "failed" || state === "completed") {
      // BullMQ already used all its attempts (or the job ended without closing the batch):
      // close it so it no longer blocks; the next pass may start a new batch (at most 3).
      await d.db.query(
        `UPDATE ml_batches SET status = 'failed', finished_at = now()
         WHERE id = $1 AND status IN ('queued', 'running')`, [batch.id]);
      notes.push(`ML batch ${batch.id} has no live job (${state}): closed as failed`);
    }
  }
  return notes;
}

/** One pass: repair, then the debounce decision, carried out. */
export async function runSweepOnce(d: SweepDeps): Promise<SweepReport> {
  const repairs = await repair(d);
  const state = await readState(d.db);
  // An import waiting for its BullMQ retry is 'failed' in the database but not finished:
  // its retry will change the data, so ML started now would be wasted.
  state.etlActive += (await d.etl.getJobCounts("delayed")).delayed ?? 0;
  const decision = decide(state, d.config);

  if (decision.action === "clear_dirty") {
    await d.db.query(
      "UPDATE pipeline_state SET dirty_since = NULL WHERE dirty_since IS NOT NULL AND data_version = $1",
      [state.dataVersion]);
  }
  if (decision.action !== "create_batch") return { decision, repairs };

  // The unique index ml_batches_one_active is the backstop against a second batch; the
  // data_version guard skips the insert if the data changed since the state was read.
  // The batch covers every change so far, so the dirty clock restarts with it: a sync that lands
  // while it runs opens a new dirty period (resolution sets dirty_since again), which waits for
  // quiet like any other instead of inheriting the old start and skipping the wait for good.
  const created = await d.db.query<{ id: string }>(
    `WITH batch AS (
       INSERT INTO ml_batches (data_version, status)
       SELECT data_version, 'queued' FROM pipeline_state WHERE data_version = $1
       ON CONFLICT DO NOTHING RETURNING id),
     restart AS (
       UPDATE pipeline_state SET dirty_since = NULL
       WHERE data_version = $1 AND EXISTS (SELECT 1 FROM batch))
     SELECT id::text FROM batch`, [state.dataVersion]);
  const batchId = created.rows[0]?.id;
  if (!batchId) return { decision: { action: "wait", reason: "the data or the batches changed meanwhile" }, repairs };
  // If Redis refuses the job, the batch stays queued without one and the repair step adds it.
  await d.ml.add("ml", { batchId }, { jobId: batchId });
  return { decision, batchId, repairs };
}

/** Rejects after ms, so a call stuck on a dropped connection cannot stall the caller. */
/** Calls onSlow once if work has not settled after ms; work itself is never abandoned. */
function reportIfSlow<T>(work: Promise<T>, ms: number, onSlow: () => void): Promise<T> {
  const timer = setTimeout(onSlow, ms);
  return work.finally(() => clearTimeout(timer));
}

/**
 * Runs the sweep now and then every intervalMs, never two passes at once: the next pass is
 * scheduled only when the current one has really ended. A pass still running after
 * passTimeoutMs (Redis is down: its connection waits for it to come back) is logged, so a stall
 * is visible; it is not abandoned, because an abandoned pass would carry on in the background
 * and passes would pile up during an outage. Postgres calls time out on their own (main.ts),
 * so only a Redis outage can hold a pass, and the loop resumes when Redis does.
 * stop() ends the loop and waits for a pass in flight, but at most stopWaitMs.
 */
export function startSweep(d: SweepDeps, log: (msg: string) => void = console.log,
                           stopWaitMs = 5_000, passTimeoutMs = 60_000): { stop(): Promise<void> } {
  let stopped = false;
  let timer: NodeJS.Timeout | undefined;
  let lastNote = "";
  const say = (msg: string) => {
    if (msg !== lastNote) log(`sweep: ${msg}`); // the same wait reason is logged once, not every 30 s
    lastNote = msg;
  };

  const pass = async (): Promise<void> => {
    try {
      const report = await reportIfSlow(runSweepOnce(d), passTimeoutMs, () =>
        say(`pass still running after ${Math.round(passTimeoutMs / 1000)} s (waiting for Redis or Postgres)`));
      for (const note of report.repairs) log(`sweep: ${note}`);
      const dec = report.decision;
      if (dec.action === "create_batch") log(`sweep: queued ML batch ${report.batchId}: ${dec.reason}`);
      else if (dec.action === "wait" || dec.action === "give_up") say(`${dec.action === "give_up" ? "gave up: " : "waiting: "}${dec.reason}`);
      else say(dec.action === "clear_dirty" ? "ML results are up to date" : "idle");
    } catch (err) {
      say(`pass failed: ${(err as Error).message}`); // the next pass simply tries again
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
