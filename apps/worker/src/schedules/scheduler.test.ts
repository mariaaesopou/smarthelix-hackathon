import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { randomUUID } from "node:crypto";
import { Queue } from "bullmq";
import { Redis } from "ioredis";
import pg from "pg";
import { defaultJobOptions, type EtlJobData } from "../queues/index.js";
import type { SchedulerConfig } from "./config.js";
import { INSERT_RUN_SQL, runSchedulerOnce, startScheduler, type Db, type SchedulerDeps } from "./scheduler.js";

const MIN = 60_000;
const DAY = 24 * 60 * MIN;
const HOUR = 60 * MIN;

// ---------- no database, no Redis ----------

test("the insert is the statement POST /sync uses, so both honour the one-active-run index", () => {
  const api = readFileSync(new URL("../../../api/src/repositories/syncRuns.ts", import.meta.url), "utf8");
  const squash = (s: string) => s.replace(/\s+/g, " ").trim();
  assert.ok(squash(api).includes(squash(INSERT_RUN_SQL).replace("RETURNING id", "RETURNING")),
    "apps/api/src/repositories/syncRuns.ts and INSERT_RUN_SQL have drifted apart");
});

test("a failing pass is logged once and the loop keeps trying", async () => {
  let calls = 0;
  const db = { query: async () => { calls++; throw new Error("database down"); } } as unknown as Db;
  const logs: string[] = [];
  const config: SchedulerConfig = { entries: [{ source: "osm", mode: "full", everyMs: DAY }], intervalMs: 10, retryFailedAfterMs: HOUR };
  const scheduler = startScheduler({ db, etl: {} as Queue<EtlJobData>, config }, (m) => logs.push(m));
  await new Promise((r) => setTimeout(r, 150));
  await scheduler.stop();
  assert.ok(calls >= 3, `the loop went on (${calls} passes)`);
  assert.equal(logs.filter((m) => m.includes("pass failed")).length, 1, "the same failure is not logged every pass");
});

test("stop() does not wait for a pass stuck on a dead connection", async () => {
  const hang = new Promise<never>(() => {});
  const db = { query: () => hang } as unknown as Db;
  const config: SchedulerConfig = { entries: [{ source: "osm", mode: "full", everyMs: DAY }], intervalMs: 60_000, retryFailedAfterMs: HOUR };
  const scheduler = startScheduler({ db, etl: {} as Queue<EtlJobData>, config }, () => {}, 50);
  const started = Date.now();
  await scheduler.stop();
  assert.ok(Date.now() - started < 1000, "shutdown must not hang on the scheduler");
});

// ---------- real passes: Postgres, in one rolled-back transaction, with a fake queue ----------

const DATABASE_URL = process.env.DATABASE_URL;
const skip = DATABASE_URL ? false : "DATABASE_URL not set";
const REDIS_URL = process.env.REDIS_URL;
const skipRedis = DATABASE_URL && REDIS_URL ? false : "DATABASE_URL and REDIS_URL are needed";

interface Added { name: string; data: EtlJobData; opts: { jobId?: string } }

function fakeQueue(failWith?: Error) {
  const added: Added[] = [];
  const queue = {
    async add(name: string, data: EtlJobData, opts: { jobId?: string }) {
      if (failWith) throw failWith;
      added.push({ name, data, opts });
    },
  } as unknown as Queue<EtlJobData>;
  return { queue, added };
}

/** Throwaway sources (zz_*), so the developer's real sync history never decides a test. */
async function withDatabase(fn: (db: pg.Client) => Promise<void>): Promise<void> {
  const client = new pg.Client({ connectionString: DATABASE_URL });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query(
      "INSERT INTO sources (name, base_url) VALUES ('zz_sched_a', 'http://zz.example'), ('zz_sched_b', 'http://zz.example')");
    await fn(client);
  } finally {
    await client.query("ROLLBACK");
    await client.end();
  }
}

const config = (...sources: string[]): SchedulerConfig => ({
  entries: sources.map((source) => ({ source, mode: "full" as const, everyMs: DAY })),
  intervalMs: 60_000,
  retryFailedAfterMs: HOUR,
});
const deps = (db: pg.Client, queue: Queue<EtlJobData>, ...sources: string[]): SchedulerDeps =>
  ({ db, etl: queue, config: config(...sources) });

const run = async (db: pg.Client, source: string) =>
  (await db.query("SELECT id, status, mode, error_code FROM sync_runs WHERE source = $1 ORDER BY created_at DESC", [source])).rows;

/** A finished run that began `agoMs` ago and took `tookMs`. */
async function finishedRun(db: pg.Client, source: string, agoMs: number, tookMs: number, status = "resolved") {
  await db.query(
    "INSERT INTO sync_runs (source, mode, status, created_at, started_at, finished_at)"
    + " VALUES ($1, 'full', $2, now() - $3 * interval '1 millisecond', now() - $3 * interval '1 millisecond',"
    + " now() - ($3 - $4) * interval '1 millisecond')", [source, status, agoMs, tookMs]);
}

test("a source that never ran gets a run row, then the job with that row's id", { skip }, async () => {
  await withDatabase(async (db) => {
    const { queue, added } = fakeQueue();
    const report = await runSchedulerOnce(deps(db, queue, "zz_sched_a"));
    const rows = await run(db, "zz_sched_a");
    assert.equal(rows.length, 1);
    assert.deepEqual([rows[0].status, rows[0].mode], ["queued", "full"]);
    assert.deepEqual(added, [{ name: "etl", data: { syncRunId: rows[0].id, source: "zz_sched_a", mode: "full" }, opts: { jobId: rows[0].id } }]);
    assert.deepEqual(report.started.map((s) => [s.source, s.runId, s.reason]), [["zz_sched_a", rows[0].id, "never synced"]]);
    assert.deepEqual(report.problems, []);
  });
});

test("a second pass starts nothing while the first run is still active", { skip }, async () => {
  await withDatabase(async (db) => {
    const { queue, added } = fakeQueue();
    await runSchedulerOnce(deps(db, queue, "zz_sched_a"));
    const second = await runSchedulerOnce(deps(db, queue, "zz_sched_a"));
    assert.equal(second.started.length, 0);
    assert.equal(added.length, 1);
    assert.equal((await run(db, "zz_sched_a")).length, 1);
  });
});

test("a run still waiting for its resolution also counts as active", { skip }, async () => {
  await withDatabase(async (db) => {
    await finishedRun(db, "zz_sched_a", 3 * DAY, MIN, "etl_done");
    const { queue, added } = fakeQueue();
    assert.equal((await runSchedulerOnce(deps(db, queue, "zz_sched_a"))).started.length, 0);
    assert.equal(added.length, 0);
  });
});

test("a recent success waits for its period; an old one is run again", { skip }, async () => {
  await withDatabase(async (db) => {
    await finishedRun(db, "zz_sched_a", 6 * HOUR, MIN);
    await finishedRun(db, "zz_sched_b", 2 * DAY, MIN);
    const { queue, added } = fakeQueue();
    const report = await runSchedulerOnce(deps(db, queue, "zz_sched_a", "zz_sched_b"));
    assert.deepEqual(report.started.map((s) => s.source), ["zz_sched_b"]);
    assert.deepEqual(added.map((a) => a.data.source), ["zz_sched_b"]);
  });
});

test("a failed run is retried after the retry delay, not the whole period", { skip }, async () => {
  await withDatabase(async (db) => {
    await finishedRun(db, "zz_sched_a", 10 * MIN, MIN, "failed");   // too soon: it may be down
    await finishedRun(db, "zz_sched_b", 2 * HOUR, MIN, "failed");   // past the hour, far short of a day
    const { queue } = fakeQueue();
    const report = await runSchedulerOnce(deps(db, queue, "zz_sched_a", "zz_sched_b"));
    assert.deepEqual(report.started.map((s) => [s.source, s.reason]), [["zz_sched_b", "the last run failed"]]);
  });
});

test("the slowest source is queued first", { skip }, async () => {
  await withDatabase(async (db) => {
    await finishedRun(db, "zz_sched_a", 3 * DAY, 20_000);        // 20 s
    await finishedRun(db, "zz_sched_b", 3 * DAY, 10 * MIN);      // 10 min
    const { queue, added } = fakeQueue();
    await runSchedulerOnce(deps(db, queue, "zz_sched_a", "zz_sched_b"));
    assert.deepEqual(added.map((a) => a.data.source), ["zz_sched_b", "zz_sched_a"]);
  });
});

test("a failed run does not count as the last duration", { skip }, async () => {
  await withDatabase(async (db) => {
    await finishedRun(db, "zz_sched_a", 3 * DAY, 20 * MIN, "failed"); // long, but it failed
    await finishedRun(db, "zz_sched_a", 4 * DAY, 30_000);              // the last success: 30 s
    await finishedRun(db, "zz_sched_b", 3 * DAY, 5 * MIN);
    const { queue, added } = fakeQueue();
    await runSchedulerOnce(deps(db, queue, "zz_sched_a", "zz_sched_b"));
    assert.deepEqual(added.map((a) => a.data.source), ["zz_sched_b", "zz_sched_a"]);
  });
});

test("a job that cannot be queued closes its row at once, so the source is not blocked", { skip }, async () => {
  await withDatabase(async (db) => {
    const { queue } = fakeQueue(new Error("redis down"));
    const report = await runSchedulerOnce(deps(db, queue, "zz_sched_a"));
    assert.equal(report.started.length, 0);
    assert.match(report.problems.join(), /zz_sched_a.*could not be queued.*redis down/);
    const [row] = await run(db, "zz_sched_a");
    assert.deepEqual([row.status, row.error_code], ["failed", "queue_unavailable"]);
    // Redis is back: the next pass (after the retry delay) is not blocked by an active row.
    await db.query("UPDATE sync_runs SET created_at = now() - interval '2 hours' WHERE source = 'zz_sched_a'");
    const healthy = fakeQueue();
    assert.equal((await runSchedulerOnce(deps(db, healthy.queue, "zz_sched_a"))).started.length, 1);
  });
});

test("one source failing does not stop the others in the same pass", { skip }, async () => {
  await withDatabase(async (db) => {
    const { queue, added } = fakeQueue();
    // A source with no row in `sources` breaks its insert (foreign key); the other still starts.
    const mixed: SchedulerConfig = { ...config("zz_sched_a"), entries: [
      { source: "zz_no_such_source", mode: "full", everyMs: DAY },
      { source: "zz_sched_a", mode: "full", everyMs: DAY }] };
    await db.query("SAVEPOINT s");
    const report = await runSchedulerOnce({ db: wrapWithSavepoints(db), etl: queue, config: mixed });
    assert.deepEqual(added.map((a) => a.data.source), ["zz_sched_a"]);
    assert.match(report.problems.join(), /zz_no_such_source/);
  });
});

/** After a failed statement a transaction is aborted; a savepoint per statement keeps the test going. */
function wrapWithSavepoints(db: pg.Client): Db {
  return {
    query: (async (text: string, values?: unknown[]) => {
      await db.query("SAVEPOINT stmt");
      try {
        const result = await db.query(text, values);
        await db.query("RELEASE SAVEPOINT stmt");
        return result;
      } catch (err) {
        await db.query("ROLLBACK TO SAVEPOINT stmt");
        throw err;
      }
    }) as Db["query"],
  };
}

test("the job really lands in a BullMQ queue, with the run's id as its id and the worker's options", { skip: skipRedis }, async () => {
  await withDatabase(async (db) => {
    const connection = new Redis(REDIS_URL as string, { maxRetriesPerRequest: null });
    // A throwaway name: the live worker reads "etl" only, so it never sees this job.
    const queue = new Queue<EtlJobData>(`zz_sched_${randomUUID()}`, { connection, defaultJobOptions });
    try {
      const report = await runSchedulerOnce({ db, etl: queue, config: config("zz_sched_a") });
      const runId = report.started[0]?.runId as string;
      const job = await queue.getJob(runId);
      assert.ok(job, "the job is in the queue under the run's id");
      assert.deepEqual(job.data, { syncRunId: runId, source: "zz_sched_a", mode: "full" });
      assert.equal(job.opts.attempts, 3, "the same retries as a job from POST /sync");
    } finally {
      await queue.obliterate({ force: true }); // only this throwaway queue
      await queue.close();
      await connection.quit();
    }
  });
});
