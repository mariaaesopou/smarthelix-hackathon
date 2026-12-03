/**
 * Rule 11, the ML debounce, as a pure function of the database state: no I/O, so every case
 * is unit-tested. sweep.ts reads the state, calls decide() and carries the decision out.
 */

export interface SweepState {
  dataVersion: number;
  /** Seconds since the data last changed, or null if it never changed. */
  quietS: number | null;
  /** Seconds since the data became dirty (first change not yet in the ML results), or null. */
  dirtyS: number | null;
  liveProfiles: number;
  /** sync_runs queued or importing, plus imports waiting for a BullMQ retry. */
  etlActive: number;
  /** sync_runs whose import finished and whose resolution has not (etl_done). */
  resolutionActive: number;
  /** ml_batches queued or running. */
  mlActive: number;
  /** Batches already created for this data_version, whatever their outcome. */
  attempts: number;
  /** ML kinds whose current run is older than dataVersion, or that have no run yet. */
  staleKinds: string[];
}

export interface DebounceConfig {
  /** Wait this long after the last change, so several syncs make one batch (60 s). */
  quietMs: number;
  /** Dirty this long: stop waiting for quiet or imports (10 min). */
  maxWaitMs: number;
  /** Batches per data_version before giving up until the data changes again (3). */
  maxAttempts: number;
}

export type Decision =
  | { action: "idle" }
  | { action: "clear_dirty" }
  | { action: "wait"; reason: string }
  | { action: "give_up"; reason: string }
  | { action: "create_batch"; reason: string };

export function decide(s: SweepState, cfg: DebounceConfig): Decision {
  if (s.staleKinds.length === 0) return s.dirtyS === null ? { action: "idle" } : { action: "clear_dirty" };
  if (s.liveProfiles === 0) return { action: "wait", reason: "no live profiles yet" };
  // Never two batches at once, and never ML on profiles that are still being resolved.
  if (s.mlActive > 0) return { action: "wait", reason: "an ML batch is already queued or running" };
  if (s.resolutionActive > 0) return { action: "wait", reason: "resolution is still running" };
  if (s.attempts >= cfg.maxAttempts) {
    return { action: "give_up", reason: `${s.attempts} batches already tried data_version ${s.dataVersion}` };
  }
  const stale = s.staleKinds.join(", ");
  // Dirty for too long: a steady trickle of syncs must not postpone ML forever.
  if (s.dirtyS !== null && s.dirtyS * 1000 >= cfg.maxWaitMs) {
    return { action: "create_batch", reason: `${stale} dirty for ${Math.round(s.dirtyS)} s, not waiting any longer` };
  }
  if (s.etlActive > 0) return { action: "wait", reason: "an import is still running" };
  if (s.quietS !== null && s.quietS * 1000 < cfg.quietMs) {
    return { action: "wait", reason: `waiting for ${Math.round(cfg.quietMs / 1000)} s without changes` };
  }
  return { action: "create_batch", reason: `${stale} out of date at data_version ${s.dataVersion}` };
}
