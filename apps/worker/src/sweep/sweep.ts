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
 */

const constants = JSON.parse(readFileSync(new URL("../../../../packages/shared/constants.json", import.meta.url), "utf8"));
/** The kinds the ml job computes; a test checks the Python side runs the same list. */
export const ML_KINDS: string[] = constants.mlKinds;

/** Job name of a job the sweep queued again; a repaired import that fails again is given up. */
export const REPAIR_JOB = "repair";
/** An import is ETL plus resolution; etl_done older than this is a job that died while resolving. */
const RESOLUTION_STALE_S = 15 * 60;

export type Db = Pick<pg.Pool, "query">;

export interface SweepConfig extends DebounceConfig {
  intervalMs: number;
  /** Rows younger than this are left alone: their job may simply not have been added yet. */
  repairAfterMs: number;
}

/** Defaults are the architecture's numbers; env overrides keep a live demo short. */
export function sweepConfigFromEnv(env: NodeJS.ProcessEnv = process.env): SweepConfig {
  const ms = (name: string, fallback: number) => {
    const value = Number(env[name] ?? fallback);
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
       (SELECT count(*) FROM sync_runs WHERE status = 'etl_done'
          AND coalesce(started_at, created_at) > now() - make_interval(secs => $2))::int AS resolution_active,
       (SELECT count(*) FROM ml_batches WHERE status IN ('queued', 'running'))::int AS ml_active,
       (SELECT count(*) FROM ml_batches WHERE data_version = ps.data_version)::int AS attempts,
       ARRAY(SELECT k FROM unnest($1::text[]) AS k
             WHERE NOT EXISTS (SELECT 1 FROM ml_current c JOIN ml_runs r ON r.id = c.run_id
                               WHERE c.kind = k AND r.data_version >= ps.data_version)) AS stale_kinds
FROM pipeline_state ps`;

export async function readState(db: Db): Promise<SweepState> {
  const { rows } = await db.query(STATE_SQL, [ML_KINDS, RESOLUTION_STALE_S]);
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

/** Rule 9: queue again the work the database calls active but Redis has lost or failed. */
async function repair(d: SweepDeps): Promise<string[]> {
  const notes: string[] = [];
  const graceS = d.config.repairAfterMs / 1000;

  const imports = await d.db.query<{ id: string; source: string; mode: EtlJobData["mode"] }>(
    `SELECT id::text, source, mode FROM sync_runs
     WHERE status IN ('queued', 'etl_running') AND created_at < now() - make_interval(secs => $1)
     ORDER BY created_at`, [graceS]);
  for (const run of imports.rows) {
    const { job, state } = await jobState(d.etl, run.id);
    const data: EtlJobData = { syncRunId: run.id, source: run.source, mode: run.mode };
    if (state === "missing" || state === "unknown") {
      await d.etl.add(REPAIR_JOB, data, { jobId: run.id });
      notes.push(`import ${run.id} (${run.source}) had no job: queued again`);
    } else if (state === "failed" && job?.name !== REPAIR_JOB) {
      // The id is taken while the failed job is kept, so remove it before adding the retry.
      await job!.remove();
      await d.etl.add(REPAIR_JOB, data, { jobId: run.id });
      notes.push(`import ${run.id} (${run.source}) died without closing its run: retried once`);
    } else if (state === "failed") {
      await d.db.query(
        `UPDATE sync_runs SET status = 'failed', error_code = 'job_lost', finished_at = now()
         WHERE id = $1 AND status IN ('queued', 'etl_running')`, [run.id]);
      notes.push(`import ${run.id} (${run.source}) failed again after a repair: closed`);
    }
  }

  const batches = await d.db.query<{ id: string }>(
    `SELECT id::text FROM ml_batches
     WHERE status IN ('queued', 'running') AND created_at < now() - make_interval(secs => $1)`, [graceS]);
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
  const decision = decide(state, d.config);

  if (decision.action === "clear_dirty") {
    await d.db.query(
      "UPDATE pipeline_state SET dirty_since = NULL WHERE dirty_since IS NOT NULL AND data_version = $1",
      [state.dataVersion]);
  }
  if (decision.action !== "create_batch") return { decision, repairs };

  // The unique index ml_batches_one_active is the backstop against a second batch; the
  // data_version guard skips the insert if the data changed since the state was read.
  const created = await d.db.query<{ id: string }>(
    `INSERT INTO ml_batches (data_version, status)
     SELECT data_version, 'queued' FROM pipeline_state WHERE data_version = $1
     ON CONFLICT DO NOTHING RETURNING id::text`, [state.dataVersion]);
  const batchId = created.rows[0]?.id;
  if (!batchId) return { decision: { action: "wait", reason: "the data or the batches changed meanwhile" }, repairs };
  // If Redis refuses the job, the batch stays queued without one and the repair step adds it.
  await d.ml.add("ml", { batchId }, { jobId: batchId });
  return { decision, batchId, repairs };
}

/** Runs the sweep now and then every intervalMs, never two passes at once. */
export function startSweep(d: SweepDeps, log: (msg: string) => void = console.log): { stop(): Promise<void> } {
  let stopped = false;
  let timer: NodeJS.Timeout | undefined;
  let lastNote = "";
  const say = (msg: string) => {
    if (msg !== lastNote) log(`sweep: ${msg}`); // the same wait reason is logged once, not every 30 s
    lastNote = msg;
  };

  const pass = async (): Promise<void> => {
    try {
      const report = await runSweepOnce(d);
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
      await running;
    },
  };
}
