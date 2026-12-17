import assert from "node:assert/strict";
import { test } from "node:test";
import type { ScheduleEntry } from "./config.js";
import { dueEntries, type SourceState } from "./rules.js";

const MIN = 60_000;
const DAY = 24 * 60 * MIN;
const HOUR = 60 * MIN;

const entry = (source: string, everyMs = DAY): ScheduleEntry => ({ source, mode: "full", everyMs });
const state = (source: string, over: Partial<SourceState> = {}): SourceState => ({
  source, busy: false, sinceLastRunMs: 2 * DAY, lastStatus: "resolved", lastDurationMs: 60_000, ...over,
});
const states = (...list: SourceState[]) => new Map(list.map((s) => [s.source, s]));
const names = (due: ReturnType<typeof dueEntries>) => due.map((d) => d.entry.source);

test("a source that never ran is due", () => {
  const due = dueEntries([entry("osm")], states(state("osm", { sinceLastRunMs: null, lastStatus: null, lastDurationMs: null })), HOUR);
  assert.deepEqual(names(due), ["osm"]);
  assert.equal(due[0]?.reason, "never synced");
});

test("a source with no row at all in the state is treated as never synced", () => {
  assert.deepEqual(names(dueEntries([entry("osm")], new Map(), HOUR)), ["osm"]);
});

test("a source is due once its period has passed, and not before", () => {
  assert.deepEqual(names(dueEntries([entry("osm")], states(state("osm", { sinceLastRunMs: DAY })), HOUR)), ["osm"]);
  assert.deepEqual(names(dueEntries([entry("osm")], states(state("osm", { sinceLastRunMs: DAY - 1 })), HOUR)), []);
});

test("a busy source is never due, however long ago it last ran", () => {
  const busy = state("osm", { busy: true, sinceLastRunMs: 30 * DAY });
  assert.deepEqual(names(dueEntries([entry("osm")], states(busy), HOUR)), []);
});

test("after a failed run the source is retried after the retry delay, not a whole period", () => {
  const failed = (since: number) => states(state("osm", { lastStatus: "failed", sinceLastRunMs: since }));
  assert.deepEqual(names(dueEntries([entry("osm", 7 * DAY)], failed(30 * MIN), HOUR)), [], "too soon: it may be down");
  const due = dueEntries([entry("osm", 7 * DAY)], failed(HOUR), HOUR);
  assert.deepEqual(names(due), ["osm"]);
  assert.equal(due[0]?.reason, "the last run failed");
});

test("a short period beats a long retry delay", () => {
  const failed = states(state("osm", { lastStatus: "failed", sinceLastRunMs: 10 * MIN }));
  assert.deepEqual(names(dueEntries([entry("osm", 10 * MIN)], failed, 6 * HOUR)), ["osm"]);
});

test("only scheduled sources are considered", () => {
  const all = states(state("osm"), state("gemi"));
  assert.deepEqual(names(dueEntries([entry("osm")], all, HOUR)), ["osm"]);
});

test("the slowest source goes first, so two lanes finish soonest", () => {
  const all = states(
    state("source_a", { lastDurationMs: 2_000 }),
    state("gemi", { lastDurationMs: 1_612_000 }),
    state("osm", { lastDurationMs: 104_000 }),
    state("freelancer", { lastDurationMs: 27_000 }),
  );
  const entries = ["source_a", "freelancer", "osm", "gemi"].map((s) => entry(s));
  assert.deepEqual(names(dueEntries(entries, all, HOUR)), ["gemi", "osm", "freelancer", "source_a"]);
});

test("a source with no measured run goes before the known ones", () => {
  const all = states(
    state("gemi", { lastDurationMs: 1_612_000 }),
    state("osm", { sinceLastRunMs: null, lastStatus: null, lastDurationMs: null }),
  );
  assert.deepEqual(names(dueEntries([entry("gemi"), entry("osm")], all, HOUR)), ["osm", "gemi"]);
});

test("equal durations are ordered by name, so a pass is repeatable", () => {
  const all = states(state("osm"), state("freelancer"), state("gemi"));
  const entries = ["osm", "gemi", "freelancer"].map((s) => entry(s));
  assert.deepEqual(names(dueEntries(entries, all, HOUR)), ["freelancer", "gemi", "osm"]);
});
