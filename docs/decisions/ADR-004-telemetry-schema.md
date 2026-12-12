# ADR-004: Telemetry schema approach

Status: Accepted (12 Dec 2026, Toby). Proposed 11 Dec 2026.

## Context

Spec amendment 10 cuts telemetry v1 to: correlated events, SQLite, configuration snapshots, a live developer panel and CSV export. Spec sections 8 and 10 still define the event names, identifiers and schema rules. Phase 0 found that some events will often not exist: Nod time to first token is absent whenever a reply does not stream (ADR-001), and Nod cancellation is never confirmed because the gateway does not cancel.

## Options

1. **Event log only.** One append-only `events` table with JSON attributes; derive turns and metrics in queries.
2. **Event log plus derived `turns` rows.** Events are the source of truth; a `turns` row is written when a turn closes, with nullable metric columns and a measurement-method field per metric.
3. **Full spec schema now** (all eight tables in spec 10.1). This is the Phase 3 scope, so it would be premature.
4. **OpenTelemetry export as the primary store.** Needs a collector and backend; out of scope for a single-host lab.

## Decision

Option 2:

- **Tables in v1:** `sessions`, `turns`, `events`, `configurations`, `system_samples`, `errors`. `benchmark_runs` and `benchmark_cases` wait for Phase 3.
- **Data rules:**
  - SQLite in WAL mode, writes through a bounded async queue that drops `system.sampled` first.
  - ULID ids.
  - Integer microsecond durations from `time.monotonic_ns`.
  - UTC ISO 8601 wall-clock times.
  - Configuration rows keyed by `sha256` of the canonical JSON snapshot.
  - Versioned migrations from the first commit.
- **Missing metrics:** metric columns are nullable. A metric that did not happen is NULL with a `*_status` of `unsupported` or `absent`, never zero (spec 8.3). `nod.response.first_token` is recorded only when a text delta for the turn actually arrives.
- **Nod-specific attributes on `nod.*` events:** `streamed` (bool), `delta_count`, `tool_steps` (count of `activity` items with `doing=tool`, if visible), `coalesce_wait_ms` (submitted to `running`, measured from state polling, labelled as a proxy).
- **Resource sampling:**
  - Host CPU, memory and load come from `/proc`.
  - Container CPU and memory come from cgroup files, mounted read-only. **No Docker socket** (hard rule 5).
  - Phase 1 must check which cgroup paths are readable without privileges.
- **Privacy and retention** (Toby's decision on spec question 7, 12 Dec 2026):
  - Timings and events only. No transcript or reply text and no audio are stored, and there is no content-logging switch in v1.
  - Each turn row stores Nod's `messageId` and `turnId`, so the words can be looked up in Nod when debugging.
  - Rows older than 90 days are deleted automatically. Deletion by date or session and a full reset are available (spec 12).

## Consequences

- One query layer derives the live panel and the CSV export from `turns`, so Phase 3 dashboards can be added without schema churn.
- Nod time to first token will be absent for many turns. The panel must show "not streamed" rather than a number.
- Container CPU without the Docker socket depends on cgroup visibility; if that fails, record host totals only and say so.
