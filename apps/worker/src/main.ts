import { Redis } from "ioredis";
import pg from "pg";
import { startWorkers } from "./consumers/index.js";
import { makeQueue, type EtlJobData, type MlJobData } from "./queues/index.js";
import { startSweep, sweepConfigFromEnv } from "./sweep/sweep.js";

const url = process.env.REDIS_URL;
if (!url) throw new Error("REDIS_URL is not set");

// BullMQ workers need blocking commands, so ioredis must not give up per request.
const connection = new Redis(url, { maxRetriesPerRequest: null });
connection.on("error", (err: Error) => console.error("redis error", err.message));
await connection.ping();

const workers = startWorkers(connection);
for (const w of workers) {
  w.on("failed", (job, err) => console.error(`${w.name} job ${job?.id} failed (attempt ${job?.attemptsMade}):`, err.message));
  w.on("error", (err) => console.error(`${w.name} worker error`, err.message));
}
console.log(`worker connected to redis; consuming: ${workers.map((w) => w.name).join(", ")}`);

// The sweep (rules 9 and 11) starts ML after syncs and repairs lost jobs. It reads Postgres;
// without DATABASE_URL (e.g. a Redis-only test setup) the worker runs without it.
const databaseUrl = process.env.DATABASE_URL;
// Timeouts: a dropped connection must fail the sweep's pass (which then simply runs again),
// never hang it.
const pool = databaseUrl
  ? new pg.Pool({ connectionString: databaseUrl, max: 2, connectionTimeoutMillis: 10_000,
                  query_timeout: 30_000, statement_timeout: 30_000 })
  : null;
pool?.on("error", (err: Error) => console.error("postgres error", err.message));
const etlQueue = makeQueue<EtlJobData>("etl", connection);
const mlQueue = makeQueue<MlJobData>("ml", connection);
const sweep = pool ? startSweep({ db: pool, etl: etlQueue, ml: mlQueue, config: sweepConfigFromEnv() }) : null;
if (!sweep) console.warn("DATABASE_URL is not set: the sweep is off, so ML will not start after syncs");

let stopping = false;
async function shutdown(): Promise<void> {
  if (stopping) return;
  stopping = true;
  console.log("shutting down: stopping child processes and closing workers");
  // Close alone leaves running jobs (and their Python/JVM children) alone, so cancel first, before
  // awaiting anything (rule 14): each processor's abort signal stops its process tree, the job
  // fails as retryable and is re-queued with backoff, and close() returns once those settled.
  for (const w of workers) w.cancelAllJobs("worker shutting down");
  // The sweep adds no new pass from here on; a pass in flight gets a few seconds at most.
  await Promise.allSettled([sweep?.stop(), ...workers.map((w) => w.close())]);
  await Promise.allSettled([etlQueue.close(), mlQueue.close()]);
  await pool?.end();
  await connection.quit();
}
for (const signal of ["SIGINT", "SIGTERM"] as const) process.once(signal, () => void shutdown());
