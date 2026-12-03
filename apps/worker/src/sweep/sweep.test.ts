import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { test } from "node:test";
import { Queue, UnrecoverableError, Worker } from "bullmq";
import { Redis } from "ioredis";
import pg from "pg";
import { defaultJobOptions, type EtlJobData, type MlJobData } from "../queues/index.js";
import { decide, type SweepState } from "./rules.js";
import { ETL_CONNECTION_PREFIX, K_ML, REPAIR_JOB, runSweepOnce, startSweep, sweepConfigFromEnv, type SweepDeps } from "./sweep.js";

// ---------- the debounce rule (no database, no Redis) ----------

const cfg = { quietMs: 60_000, maxWaitMs: 600_000, maxAttempts: 3 };
const dirty = (over: Partial<SweepState> = {}): SweepState => ({
  dataVersion: 7, quietS: 120, dirtyS: 120, liveProfiles: 2050, etlActive: 0, resolutionActive: 0,
  mlActive: 0, attempts: 0, staleKinds: ["similarity", "matching", "clustering"], ...over,
});

test("stale results and a quiet minute make one batch", () => {
  assert.equal(decide(dirty(), cfg).action, "create_batch");
});

test("fresh results: idle, or clear the dirty mark", () => {
  assert.deepEqual(decide(dirty({ staleKinds: [], dirtyS: null }), cfg), { action: "idle" });
  assert.deepEqual(decide(dirty({ staleKinds: [] }), cfg), { action: "clear_dirty" });
});

test("data that changed a moment ago waits, so several syncs make one batch", () => {
  assert.equal(decide(dirty({ quietS: 20 }), cfg).action, "wait");
  assert.equal(decide(dirty({ quietS: null, dirtyS: null }), cfg).action, "create_batch"); // seeded, never changed
});

test("an import still running waits, until the data has been dirty for 10 minutes", () => {
  assert.equal(decide(dirty({ etlActive: 1 }), cfg).action, "wait");
  assert.equal(decide(dirty({ etlActive: 1, quietS: 5, dirtyS: 601 }), cfg).action, "create_batch");
});

test("resolution or ML still running always waits, even after 10 minutes", () => {
  assert.equal(decide(dirty({ resolutionActive: 1, dirtyS: 3600 }), cfg).action, "wait");
  assert.equal(decide(dirty({ mlActive: 1, dirtyS: 3600 }), cfg).action, "wait");
});

test("three batches for one data_version is enough until the data changes", () => {
  assert.equal(decide(dirty({ attempts: 3 }), cfg).action, "give_up");
  assert.equal(decide(dirty({ attempts: 2 }), cfg).action, "create_batch");
});

test("no live profiles: nothing to compute", () => {
  assert.equal(decide(dirty({ liveProfiles: 0 }), cfg).action, "wait");
});

test("the defaults are the architecture's numbers; env can shorten them", () => {
  assert.deepEqual(sweepConfigFromEnv({}), {
    intervalMs: 30_000, quietMs: 60_000, maxWaitMs: 600_000, maxAttempts: 3, repairAfterMs: 120_000,
  });
  assert.equal(sweepConfigFromEnv({ ML_QUIET_MS: "5000" }).quietMs, 5000);
  assert.throws(() => sweepConfigFromEnv({ SWEEP_INTERVAL_MS: "soon" }));
  // compose passes ${X:-}: set but empty means the default, not 0
  assert.equal(sweepConfigFromEnv({ SWEEP_INTERVAL_MS: "", ML_QUIET_MS: " " }).intervalMs, 30_000);
});

test("a stuck pass is reported, and no second pass starts until it really ends", async () => {
  let calls = 0;
  let release!: () => void;
  const gate = new Promise<void>((r) => { release = r; });
  const db = { query: async () => { calls++; await gate; throw new Error("connection back, data gone"); } };
  const logs: string[] = [];
  const sweep = startSweep({ db: db as unknown as SweepDeps["db"], etl: {} as SweepDeps["etl"], ml: {} as SweepDeps["ml"],
    config: { ...sweepConfigFromEnv({}), intervalMs: 10 } }, (m) => logs.push(m), 50, 40);
  await new Promise((r) => setTimeout(r, 200));
  assert.equal(calls, 1, "no pass piles up behind the stuck one");
  assert.ok(logs.some((m) => m.includes("pass still running after")), logs.join(" | "));
  release(); // the outage ends: the pass finishes, and the loop goes on
  await new Promise((r) => setTimeout(r, 100));
  assert.ok(calls >= 2, `the loop resumed (${calls} passes)`);
  await sweep.stop();
});

test("stop() does not wait for a pass stuck on a dead connection", async () => {
  const hang = new Promise<never>(() => {});
  const stuck = { query: () => hang } as unknown as SweepDeps["db"];
  const sweep = startSweep({ db: stuck, etl: {} as SweepDeps["etl"], ml: {} as SweepDeps["ml"],
    config: { ...sweepConfigFromEnv({}), intervalMs: 60_000 } }, () => {}, 50);
  const started = Date.now();
  await sweep.stop();
  assert.ok(Date.now() - started < 1000, "shutdown must reach cancelAllJobs quickly");
});

// ---------- real passes: Postgres (one rolled-back transaction) and Redis (throwaway queues) ----------

const DATABASE_URL = process.env.DATABASE_URL;
const REDIS_URL = process.env.REDIS_URL;
const integration = DATABASE_URL && REDIS_URL ? test : test.skip;

async function harness() {
  const client = new pg.Client({ connectionString: DATABASE_URL });
  await client.connect();
  await client.query("BEGIN");
  // A clean slate inside the transaction: nothing active, and data newer than every ML run.
  await client.query("UPDATE sync_runs SET status = 'failed' WHERE status IN ('queued', 'etl_running', 'etl_done')");
  await client.query("UPDATE ml_batches SET status = 'failed' WHERE status IN ('queued', 'running')");
  await client.query(`UPDATE pipeline_state SET data_version = data_version + 1000,
    last_change_at = now() - interval '5 minutes', dirty_since = now() - interval '5 minutes'`);
  const connection = new Redis(REDIS_URL!, { maxRetriesPerRequest: null });
  const etl = new Queue<EtlJobData>(`test-etl-${randomUUID()}`, { connection, defaultJobOptions });
  const ml = new Queue<MlJobData>(`test-ml-${randomUUID()}`, { connection, defaultJobOptions });
  const deps: SweepDeps = {
    db: client as unknown as SweepDeps["db"], etl, ml,
    config: { intervalMs: 1000, quietMs: 60_000, maxWaitMs: 600_000, maxAttempts: 3, repairAfterMs: 60_000 },
  };
  const close = async () => {
    await client.query("ROLLBACK");
    await client.end();
    for (const q of [etl, ml]) {
      await q.obliterate({ force: true });
      await q.close();
    }
    connection.disconnect();
  };
  return { client, connection, etl, ml, deps, close };
}

/** Fails every waiting job of a queue, the way a crashing worker would. */
async function failAll(queue: Queue, connection: Redis, ids: string[]) {
  const worker = new Worker(queue.name, async () => { throw new UnrecoverableError("simulated crash"); }, { connection });
  for (let i = 0; i < 50; i++) {
    const states = await Promise.all(ids.map(async (id) => (await queue.getJob(id))?.getState()));
    if (states.every((s) => s === "failed")) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  await worker.close();
}

integration("a stale, quiet database gets exactly one batch and one ml job; the next pass waits", async () => {
  const h = await harness();
  try {
    const first = await runSweepOnce(h.deps);
    assert.equal(first.decision.action, "create_batch");
    const batch = await h.client.query("SELECT status, data_version FROM ml_batches WHERE id = $1", [first.batchId]);
    const version = await h.client.query("SELECT data_version FROM pipeline_state");
    assert.equal(batch.rows[0].status, "queued");
    assert.equal(batch.rows[0].data_version, version.rows[0].data_version);
    assert.equal((await h.ml.getJob(first.batchId!))?.data.batchId, first.batchId, "the job id is the batch id");

    const second = await runSweepOnce(h.deps);
    assert.deepEqual(second.decision, { action: "wait", reason: "an ML batch is already queued or running" });
    assert.equal(second.batchId, undefined);
  } finally {
    await h.close();
  }
});

integration("data changed a moment ago: no batch yet", async () => {
  const h = await harness();
  try {
    await h.client.query("UPDATE pipeline_state SET last_change_at = now()");
    const report = await runSweepOnce(h.deps);
    assert.equal(report.decision.action, "wait");
    assert.equal(report.batchId, undefined);
  } finally {
    await h.close();
  }
});

integration("lost import jobs are queued again, retried once, then their runs are closed", async () => {
  const h = await harness();
  try {
    const insert = (source: string) => h.client.query(
      `INSERT INTO sync_runs (source, mode, status, created_at) VALUES ($1, 'incremental', 'queued', now() - interval '10 minutes')
       RETURNING id::text`, [source]).then((r) => r.rows[0].id as string);
    const lost = await insert("source_a"); // its job vanished (Redis restarted)
    const crashed = await insert("source_b"); // its job failed without the run being closed
    await h.etl.add("etl", { syncRunId: crashed, source: "source_b", mode: "incremental" }, { jobId: crashed });
    await failAll(h.etl, h.connection, [crashed]);

    const first = await runSweepOnce(h.deps);
    assert.equal(first.repairs.length, 2);
    for (const id of [lost, crashed]) {
      const job = await h.etl.getJob(id);
      assert.equal(job?.name, REPAIR_JOB);
      assert.equal(await job?.getState(), "waiting");
    }

    await failAll(h.etl, h.connection, [lost, crashed]); // the repaired jobs fail too
    await runSweepOnce(h.deps);
    const runs = await h.client.query("SELECT status, error_code FROM sync_runs WHERE id = ANY($1)", [[lost, crashed]]);
    assert.deepEqual(runs.rows.map((r) => [r.status, r.error_code]), [["failed", "job_lost"], ["failed", "job_lost"]]);
  } finally {
    await h.close();
  }
});

/** Completes every waiting job of a queue without closing its row, the way a buggy job would. */
async function completeAll(queue: Queue, connection: Redis, ids: string[]) {
  const worker = new Worker(queue.name, async () => "done", { connection });
  for (let i = 0; i < 50; i++) {
    const states = await Promise.all(ids.map(async (id) => (await queue.getJob(id))?.getState()));
    if (states.every((s) => s === "completed")) break;
    await new Promise((r) => setTimeout(r, 100));
  }
  await worker.close();
}

integration("an import that finishes while the sweep looks at it is not repaired", async () => {
  const h = await harness();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO sync_runs (source, mode, status, created_at) VALUES ('source_a', 'full', 'etl_running', now() - interval '10 minutes')
       RETURNING id::text`);
    const id = rows[0].id as string;
    await h.etl.add("etl", { syncRunId: id, source: "source_a", mode: "full" }, { jobId: id });
    await completeAll(h.etl, h.connection, [id]);
    // The import closes its row right after the sweep has read the active runs.
    let closed = false;
    const racing = {
      query: async (text: string, params?: unknown[]) => {
        const result = await h.client.query(text, params);
        if (!closed && text.includes("FROM sync_runs r")) {
          closed = true;
          await h.client.query("UPDATE sync_runs SET status = 'resolved', finished_at = now() WHERE id = $1", [id]);
        }
        return result;
      },
    } as unknown as SweepDeps["db"];
    const report = await runSweepOnce({ ...h.deps, db: racing });
    assert.deepEqual(report.repairs, []);
    assert.equal((await h.etl.getJob(id))?.name, "etl", "its own completed job, no repair job");
  } finally {
    await h.close();
  }
});

integration("a new batch restarts the dirty clock, so the next sync waits for quiet again", async () => {
  const h = await harness();
  try {
    const first = await runSweepOnce(h.deps);
    assert.equal(first.decision.action, "create_batch");
    const { rows } = await h.client.query("SELECT dirty_since FROM pipeline_state");
    assert.equal(rows[0].dirty_since, null);
  } finally {
    await h.close();
  }
});

integration("a run stuck at etl_done while a newer import of its source is queued is closed, not re-queued", async () => {
  const h = await harness();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO sync_runs (source, mode, status, created_at) VALUES ('source_a', 'full', 'etl_done', now() - interval '10 minutes')
       RETURNING id::text`);
    const stuck = rows[0].id as string;
    await h.client.query("INSERT INTO sync_runs (source, mode, status) VALUES ('source_a', 'incremental', 'queued')");
    const report = await runSweepOnce(h.deps);
    assert.equal(await h.etl.getJob(stuck), undefined, "a retry would only collide with the newer run");
    const run = await h.client.query("SELECT status, error_code FROM sync_runs WHERE id = $1", [stuck]);
    assert.deepEqual([run.rows[0].status, run.rows[0].error_code], ["failed", "superseded"]);
    assert.ok(report.repairs.some((n) => n.includes(stuck)));
  } finally {
    await h.close();
  }
});

integration("an import whose job completed without closing its run is retried once, as one attempt", async () => {
  const h = await harness();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO sync_runs (source, mode, status, created_at) VALUES ('source_b', 'full', 'etl_running', now() - interval '10 minutes')
       RETURNING id::text`);
    const id = rows[0].id as string;
    await h.etl.add("etl", { syncRunId: id, source: "source_b", mode: "full" }, { jobId: id });
    await completeAll(h.etl, h.connection, [id]);
    await runSweepOnce(h.deps);
    const repairJob = await h.etl.getJob(id);
    assert.equal(repairJob?.name, REPAIR_JOB);
    assert.equal(repairJob?.opts.attempts, 1, "retried once means one attempt, not the queue's three");
    await completeAll(h.etl, h.connection, [id]); // the repair also ends without closing it
    await runSweepOnce(h.deps);
    const run = await h.client.query("SELECT status, error_code FROM sync_runs WHERE id = $1", [id]);
    assert.deepEqual([run.rows[0].status, run.rows[0].error_code], ["failed", "job_lost"]);
  } finally {
    await h.close();
  }
});

/** A second connection standing in for another process: an import by hand, or an ML job. */
async function otherProcess(applicationName?: string) {
  const c = new pg.Client({ connectionString: DATABASE_URL, application_name: applicationName });
  await c.connect();
  return c;
}

integration("an import that is still alive is never queued again, even without a job", async () => {
  const h = await harness();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO sync_runs (source, mode, status, created_at) VALUES ('source_a', 'full', 'etl_running', now() - interval '10 minutes')
       RETURNING id::text`);
    const id = rows[0].id as string;
    const byHand = await otherProcess(ETL_CONNECTION_PREFIX + id); // `pnpm etl:a`: no BullMQ job
    try {
      const report = await runSweepOnce(h.deps);
      assert.deepEqual(report.repairs, []);
      assert.equal(await h.etl.getJob(id), undefined);
    } finally {
      await byHand.end();
    }
    // The harness runs inside one transaction, which freezes pg_stat_activity (the sweep itself
    // queries outside one): drop the snapshot until the closed connection is gone from it.
    for (let i = 0; i < 50; i++) {
      await h.client.query("SELECT pg_stat_clear_snapshot()");
      const { rows: live } = await h.client.query(
        "SELECT 1 FROM pg_stat_activity WHERE application_name = $1", [ETL_CONNECTION_PREFIX + id]);
      if (!live.length) break;
      await new Promise((r) => setTimeout(r, 50));
    }
    const after = await runSweepOnce(h.deps); // the process is gone now: that one is lost
    assert.equal(after.repairs.length, 1);
    assert.equal((await h.etl.getJob(id))?.name, REPAIR_JOB);
  } finally {
    await h.close();
  }
});

integration("an import that died while resolving is queued again, and ML waits for it", async () => {
  const h = await harness();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO sync_runs (source, mode, status, created_at) VALUES ('source_b', 'incremental', 'etl_done', now() - interval '10 minutes')
       RETURNING id::text`);
    const id = rows[0].id as string;
    const report = await runSweepOnce(h.deps);
    assert.equal((await h.etl.getJob(id))?.name, REPAIR_JOB);
    assert.deepEqual(report.decision, { action: "wait", reason: "resolution is still running" });
  } finally {
    await h.close();
  }
});

integration("an import waiting for its retry holds ML back", async () => {
  const h = await harness();
  try {
    await h.etl.add("etl", { syncRunId: randomUUID(), source: "source_a", mode: "full" }, { delay: 60_000 });
    const report = await runSweepOnce(h.deps);
    assert.deepEqual(report.decision, { action: "wait", reason: "an import is still running" });
  } finally {
    await h.close();
  }
});

integration("a by-hand ML run (K_ML held, no job) keeps its batch: no repair job, not closed", async () => {
  const h = await harness();
  const mlJob = await otherProcess();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO ml_batches (data_version, status, created_at)
       SELECT data_version, 'running', now() - interval '10 minutes' FROM pipeline_state RETURNING id::text`);
    const id = rows[0].id as string;
    await mlJob.query("SELECT pg_advisory_lock($1)", [K_ML]);
    const report = await runSweepOnce(h.deps);
    assert.deepEqual(report.repairs, []);
    assert.equal(await h.ml.getJob(id), undefined);
    const batch = await h.client.query("SELECT status FROM ml_batches WHERE id = $1", [id]);
    assert.equal(batch.rows[0].status, "running");
  } finally {
    await mlJob.end();
    await h.close();
  }
});

integration("an ML batch whose job used up its attempts is closed so it stops blocking", async () => {
  const h = await harness();
  try {
    const { rows } = await h.client.query(
      `INSERT INTO ml_batches (data_version, status, created_at)
       SELECT data_version, 'queued', now() - interval '10 minutes' FROM pipeline_state RETURNING id::text`);
    const id = rows[0].id as string;
    await h.ml.add("ml", { batchId: id }, { jobId: id });
    await failAll(h.ml, h.connection, [id]);
    const report = await runSweepOnce(h.deps);
    const batch = await h.client.query("SELECT status FROM ml_batches WHERE id = $1", [id]);
    assert.equal(batch.rows[0].status, "failed");
    assert.ok(report.repairs.some((note) => note.includes(id)));
  } finally {
    await h.close();
  }
});
