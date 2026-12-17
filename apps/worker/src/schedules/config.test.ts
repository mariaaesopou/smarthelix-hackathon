import assert from "node:assert/strict";
import { test } from "node:test";
import { MIN_EVERY_MS, parseDuration, parseSchedule, schedulerConfigFromEnv, SYNC_SOURCES } from "./config.js";

test("durations: seconds, minutes, hours and days", () => {
  assert.equal(parseDuration("90s"), 90_000);
  assert.equal(parseDuration("30m"), 1_800_000);
  assert.equal(parseDuration("12h"), 43_200_000);
  assert.equal(parseDuration("7d"), 604_800_000);
  assert.equal(parseDuration(" 2 h "), 7_200_000);
});

test("a duration without a unit, or with a word, is an error", () => {
  for (const bad of ["", "7", "d", "1w", "soon", "-5m", "1.5h"]) assert.throws(() => parseDuration(bad), /not a duration/, bad);
});

test("a schedule names sources, modes and periods", () => {
  assert.deepEqual(parseSchedule("osm:incremental:1d, freelancer:full:7d"), [
    { source: "osm", mode: "incremental", everyMs: 86_400_000 },
    { source: "freelancer", mode: "full", everyMs: 604_800_000 },
  ]);
});

test("a source without a connector, a bad mode, a duplicate or a too short period is refused", () => {
  assert.throws(() => parseSchedule("nope:full:1d"), /no connector/);
  assert.throws(() => parseSchedule("osm:sometimes:1d"), /not a sync mode/);
  assert.throws(() => parseSchedule("osm:full:1d,osm:incremental:2d"), /twice/);
  assert.throws(() => parseSchedule("osm:full:30s"), /under 1 minute/);
  assert.throws(() => parseSchedule("osm:full"), /source:mode:every/);
  assert.throws(() => parseSchedule("osm:full:1d,"), /source:mode:every/, "a stray comma is a mistake, not a skipped source");
});

test("the shortest allowed period is one minute", () => {
  assert.equal(MIN_EVERY_MS, 60_000);
  assert.equal(parseSchedule("osm:full:1m")[0]?.everyMs, 60_000);
});

test("every source the API accepts can be scheduled", () => {
  for (const source of SYNC_SOURCES) assert.equal(parseSchedule(`${source}:incremental:1d`).length, 1);
});

test("the scheduler is off unless SYNC_SCHEDULE names a source", () => {
  assert.equal(schedulerConfigFromEnv({}), null);
  assert.equal(schedulerConfigFromEnv({ SYNC_SCHEDULE: "" }), null);       // compose's ${SYNC_SCHEDULE:-}
  assert.equal(schedulerConfigFromEnv({ SYNC_SCHEDULE: "   " }), null);
});

test("the defaults: look every minute, retry a failed source after an hour", () => {
  const cfg = schedulerConfigFromEnv({ SYNC_SCHEDULE: "osm:incremental:1d" });
  assert.deepEqual(cfg, {
    entries: [{ source: "osm", mode: "incremental", everyMs: 86_400_000 }],
    intervalMs: 60_000,
    retryFailedAfterMs: 3_600_000,
  });
});

test("env can change the timings; empty means the default, and nonsense is an error", () => {
  const base = { SYNC_SCHEDULE: "osm:incremental:1d" };
  assert.equal(schedulerConfigFromEnv({ ...base, SCHEDULER_INTERVAL_MS: "5000" })?.intervalMs, 5000);
  assert.equal(schedulerConfigFromEnv({ ...base, SCHEDULER_INTERVAL_MS: "", SCHEDULE_RETRY_FAILED_AFTER_MS: " " })?.intervalMs, 60_000);
  assert.throws(() => schedulerConfigFromEnv({ ...base, SCHEDULER_INTERVAL_MS: "soon" }), /SCHEDULER_INTERVAL_MS/);
  assert.throws(() => schedulerConfigFromEnv({ ...base, SCHEDULE_RETRY_FAILED_AFTER_MS: "0" }), /SCHEDULE_RETRY_FAILED_AFTER_MS/);
});

test("a bad schedule stops the worker at start, loudly, instead of silently skipping", () => {
  assert.throws(() => schedulerConfigFromEnv({ SYNC_SCHEDULE: "osm:incremental:soon" }));
});
