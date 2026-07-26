# Risk Scoring — Phase 3A: Pure Deterministic Risk Rule Engine

> Status: implements the Phase 3A subset of README.md §9 ("Rule Engine") and §10 ("ระดับความเสี่ยง"), under the approved Phase 3A policy `phase3a-v1`. This document describes exactly what the Phase 3A code in `backend/app/rules/risk_rule_engine.py` implements — nothing more.

## Scope and exclusions

Phase 3A is **pure, in-memory scoring logic only**. It consumes already-resolved scalar facts (`HotspotRiskEvaluationInput`) and a versioned policy (`RiskScoringPolicy`), and returns an immutable result (`RiskEvaluationResult`). It does **not**:

- connect to a database, use a SQLAlchemy `Session`, or reference any ORM model or repository
- expose an HTTP API or FastAPI router
- perform polygon containment, zone classification, or heat-source/burn-permission classification (those remain `zone_classification_service.py` and `heat_source_classification_service.py`'s jobs — Phase 3A only receives their *already-computed* results)
- persist an evaluation, create an alert, or send a notification
- integrate with a worker, NASA FIRMS, or any network call

**FRP, `confidence_raw`/`confidence_normalized`, `brightness_primary`/`brightness_secondary`, `day_night`, `scan`, `track`, `satellite`, `instrument`, and `source_dataset` are explicitly deferred.** None of these fields exist anywhere in the Phase 3A input contract, and none influence the Phase 3A score. A future phase may reintroduce some of these as AI-model features (README §11) or as additional rule-engine inputs, but that requires a new, separately-approved policy version — never a silent addition to `phase3a-v1`.

## Formula

```text
base_score
+ zone_adjustment
+ (policy.permanent_source_adjustment, applied at most once)
+ (policy.burn_permission_adjustment, applied at most once)
= raw_score

final_score = clamp(raw_score, policy.score_min, policy.score_max)
```

- `base_score` comes from the `area_type.default_risk_score` of the **resolved winning monitoring zone** (i.e. the single zone `zone_classification_service.classify_point()` already resolved via its highest-priority-wins rule — Phase 3A never re-runs that resolution itself).
- `zone_adjustment` is that same winning zone's `monitoring_zone.risk_score_adjustment`, applied unconditionally (including when it is exactly `0`).
- The permanent-source adjustment applies **exactly once** whenever `confirmed_normal_source_ids` is non-empty, regardless of how many sources match — never once per matching source.
- The burn-permission adjustment applies **exactly once** whenever `valid_permission_ids` is non-empty, regardless of how many valid permissions match — never once per matching permission.
- **Both adjustments may apply independently and simultaneously** when both a confirmed source and a valid permission exist for the same hotspot — there is no precedence rule between them; each applies in full, and clamping happens only once, after both are summed in.

## Initial policy: `phase3a-v1`

| Parameter | Value |
|---|---:|
| `policy_version` | `"phase3a-v1"` |
| `score_min` | `0` |
| `score_max` | `100` |
| `permanent_source_adjustment` | `-30` |
| `burn_permission_adjustment` | `-20` |

**`-30` and `-20` are Phase 3A v1 policy parameters, not universal scientific constants.** They are the values approved for this specific policy version, centralized entirely inside the `RiskScoringPolicy` object returned by `build_phase3a_v1_policy()` — the scoring formula itself (`evaluate_hotspot_risk()`) reads them from the supplied policy and contains no hardcoded `-30`/`-20`/threshold literal of its own. A future re-tuning of either value is always a **new** `policy_version` (e.g. `"phase3a-v2"`), never an in-place edit of `phase3a-v1`'s meaning.

## Risk bands (`phase3a-v1`)

| Score range | `risk_level` |
|---:|---|
| 0–29 | `low` |
| 30–49 | `watch` |
| 50–69 | `medium` |
| 70–84 | `high` |
| 85–100 | `critical` |

Matches README.md §10 exactly. Bands are validated to be contiguous, non-overlapping, and to cover `[score_min, score_max]` with no gap — `_resolve_risk_level()` is guaranteed to find exactly one matching band for any already-clamped score.

## Contribution ordering

`RiskEvaluationResult.contributions` (and the parallel `reason_codes`) are always built in this exact, fixed order — never dict/set iteration order:

1. `base_area_type` — the base score itself
2. `monitoring_zone_adjustment` — the winning zone's adjustment (always present, even when `0`)
3. `permanent_heat_source_context` — only if `confirmed_normal_source_ids` is non-empty
4. `valid_burn_permission_context` — only if `valid_permission_ids` is non-empty
5. `score_clamp` — only when clamping actually changed the raw score

Summing every `RuleContribution.points` in a result always equals `final_score` exactly, including the clamp correction — the clamp entry's `points` is defined as `final_score - raw_score`.

## Clamping

`raw_score` (the unclamped sum of every applicable contribution) is always clamped to `[policy.score_min, policy.score_max]` before a `risk_level` is resolved. `raw_score` itself is preserved unclamped on the result for transparency/audit purposes; only `final_score` is the clamped value actually mapped to a risk band.

## Never-drop / configuration-error behavior

A hotspot is **never dropped, and evaluation never crashes**, when its zone/base-score/zone-adjustment facts are missing or ambiguous (e.g. a zone-priority tie upstream, or an area-type row that could not be resolved). In that case:

- `evaluation_status = "configuration_error"`
- `raw_score = None`, `final_score = None`, `risk_level = None` — **no score is ever calculated**, and zero is never silently substituted for a missing base score or zone adjustment
- `requires_full_evaluation = True` — a hardcoded literal on every return path, mirroring `HeatSourceClassificationResult.requires_full_evaluation`'s Phase 2.9B guarantee exactly
- fixed categorical reason codes only (`zone_priority_tie`, `base_score_unavailable`, `zone_adjustment_unavailable`, or the safe fallback `configuration_error_unspecified` for any caller-supplied code outside that fixed set — an unrecognized code string is **never** reflected verbatim in a result or exception)
- already-known safe IDs (`matched_zone_id`, `confirmed_normal_source_ids`, `valid_permission_ids`) are preserved on the result even though no score was computed
- a confirmed source or valid permission present alongside a configuration error **never** turns it into a scored result — the configuration error always wins

This result is designed to continue through a future pipeline as an explicit, typed "incomplete evaluation" — never silently discarded.

## What Phase 3A deliberately does not do

- **No persistence.** Nothing here writes to a database. A future Phase 3B may load `RiskScoringPolicy` values from a database table (making them admin-configurable, per README §9's own instruction that "all scores must be configurable from the database in the future") and persist `RiskEvaluationResult` rows against `satellite_hotspot` — that is out of scope for Phase 3A.
- **No API.** There is no HTTP endpoint anywhere in this phase.
- **No alerting.** Risk-level-to-notification-tier behavior (README §14) is a future Phase 3C/3D concern, not implemented here.
- **No notification delivery.** LINE/SMS/email integrations (README §18) are unrelated to this phase.
- **No FRP/confidence/AI scoring.** These remain README §11's AI-model concern (Phase 5), deliberately excluded from the Rule Engine in Phase 3A.

## Policy versioning

Any future change to a scoring parameter or risk-band boundary requires a **new `policy_version` string** built by a new/updated factory function — `RiskScoringPolicy` instances are immutable (frozen dataclasses) and are never mutated in place. `RiskEvaluationResult.policy_version` always records exactly which policy version produced that result, so historical evaluations remain interpretable even after the approved policy changes.

## Phase 3B1 — Risk Scoring Policy Persistence Foundation

Phase 3B1 adds **database persistence for `RiskScoringPolicy` itself** — it does not change the Phase 3A engine (`app/rules/risk_rule_engine.py` is byte-identical) and does not yet persist any evaluation result.

### Normalized tables

Two new tables, created by migration `0008_risk_scoring_policy`:

- **`risk_scoring_policy`** — one row per registered policy: `policy_version`, `score_min`, `score_max`, `permanent_source_adjustment`, `burn_permission_adjustment`, `is_active`, a generated `active_policy_slot` column, and `created_at`.
- **`risk_scoring_policy_band`** — one row per named `[min_score, max_score]` band, foreign-keyed to `risk_scoring_policy`.

Both are plain parameter registries — no executable code or arbitrary expression is ever stored in either table.

### At most one active policy — database-enforced

`active_policy_slot` is a MySQL generated column (`GENERATED ALWAYS AS (CASE WHEN is_active = 1 THEN 1 ELSE NULL END) STORED`): `1` when a policy is active, `NULL` otherwise. A `UNIQUE` constraint on that column permits any number of `NULL`s (any number of inactive policies) but **at most one row with slot `1`** — this is the actual database-level enforcement of "at most one active policy," not merely an application-level convention. Application-level `SELECT ... FOR UPDATE` (see `RiskScoringPolicyRepository.get_active_for_update()`) supports an orderly activation sequence, but the `UNIQUE` constraint remains the final race-protection layer regardless.

### Immutability

Policy values and bands are **immutable after registration** — there is no update method for any score/adjustment/band field anywhere in `RiskScoringPolicyRepository` or `RiskScoringPolicyService`, and no hard-delete method either. **The only mutation possible is activation state** (`is_active`, via `RiskScoringPolicyService.activate_policy()`), never a general-purpose update.

### Seeding is explicit, not automatic

Migration `0008` creates the schema only — it never inserts a `phase3a-v1` row. `phase3a-v1` is registered and activated by a separate, explicit, idempotent script (`scripts/seed_risk_scoring_policy.py`), run manually. It is never invoked from a migration, application startup, or worker startup. The script registers `phase3a-v1` idempotently (a no-op if already registered with identical values, a safe failure if registered with different values), and only activates it if no policy is currently active — it never deactivates a different already-active policy automatically.

### Loading

`RiskScoringPolicyService.load_active_policy()` reads the active `risk_scoring_policy` row and its bands and returns the **existing, unchanged Phase 3A `RiskScoringPolicy` frozen dataclass** — reusing its own `__post_init__` validation (score range, non-positive adjustments, complete/gap-free/non-overlapping band coverage) rather than reimplementing it. No ORM object, `Session`, or repository instance is ever returned. Row-local integrity (a single band's `min_score <= max_score`, a policy's `score_min <= score_max`, non-positive adjustments) is enforced by database `CHECK` constraints; the cross-row invariant that one policy's bands together form a complete cover of `[score_min, score_max]` is **not** something MySQL can express across an arbitrary number of sibling rows, so that check belongs entirely to this reused Phase 3A validation.

### Still not in scope

No evaluation persistence (`hotspot_risk_evaluation` is deferred to Phase 3B2, in a separate migration `0009`), no API/router, no worker integration, no alert or notification code. Phase 3B1 is schema, model, repository, service, and a manual seed script only.

## Phase 3B2 — Hotspot Risk Evaluation Persistence and Integration

Phase 3B2 adds **append-only persistence for one hotspot's risk-evaluation outcome**, and the integration service that produces it by combining monitoring-area containment (Phase 2.6), monitoring-zone classification (Phase 2.7A), `area_type.default_risk_score`, heat-source/burn-permission facts (Phase 2.9B), the active Phase 3B1 policy, and the unchanged Phase 3A rule engine (`app/rules/risk_rule_engine.py`, byte-identical). It does not implement an API, worker, scheduler, alert, or notification.

### `satellite_hotspot` remains immutable

No field on `satellite_hotspot` (including `monitoring_area_id` and `is_within_monitoring_scope`) is ever written by this phase. Every resolved fact belongs exclusively to the new `hotspot_risk_evaluation` table, one append-only row per evaluation attempt.

### Scope resolution

Resolved by `HotspotRiskEvaluationService` itself, entirely *before* `risk_rule_engine` is ever invoked — there is no scoring concept for a hotspot with no matched zone:

| Condition | `evaluation_status` | reason code | persisted |
|---|---|---|---|
| Outside every active monitoring area | `outside_monitoring_scope` | `outside_all_monitoring_areas` | no `monitoring_area_id`, no `zone_id`, no score |
| Inside an active monitoring area, no matching active zone | `outside_monitoring_scope` | `no_matching_zone` | `monitoring_area_id` only |
| More than one active monitoring area contains the point | `configuration_error` | `ambiguous_monitoring_area` | neither id; never guessed |
| A monitoring-zone priority tie | `configuration_error` | `zone_priority_tie` | `monitoring_area_id` only |

The zone-priority-tie case deliberately reuses `risk_rule_engine`'s own, already-approved `CONFIG_ERROR_ZONE_PRIORITY_TIE` / `"zone_priority_tie"` configuration-error vocabulary (via `HotspotRiskEvaluationInput.configuration_error_codes`) instead of introducing a second, competing reason code for the same condition. `ambiguous_monitoring_area` and the two `outside_monitoring_scope` reasons have no equivalent inside `risk_rule_engine` at all — those rows are built directly, without ever constructing a `HotspotRiskEvaluationInput`.

### Policy loading

Exactly one active policy is loaded once per `evaluate_many()` call — never once per hotspot — via `RiskScoringPolicyService.load_active_policy()` (the same unchanged Phase 3A `RiskScoringPolicy` dataclass) plus `RiskScoringPolicyRepository.get_active()` for its `policy_id`. A missing or invalid active policy raises before any evaluation row for that cycle is written; `phase3a-v1` (or any other hardcoded policy) is never silently substituted.

### `hotspot_risk_evaluation`

Created by migration `0009`. `evaluation_id` primary key; `hotspot_id`/`policy_id`/`policy_version`/`input_fingerprint` together identify one evaluation attempt; every other column is that attempt's resolved outcome (`evaluation_status`, `monitoring_area_id`, `zone_id`, `base_score`, `zone_adjustment`, `raw_score`, `final_score`, `risk_level`, `contributions`, `reason_codes`, `confirmed_normal_source_ids`, `valid_permission_ids`, `requires_full_evaluation`, `created_at`).

`ck_hotspot_risk_evaluation_status_field_consistency` is this table's database-level enforcement of the scope-resolution rules above: a `'scored'` row always has `base_score`/`zone_adjustment`/`raw_score`/`final_score`/`risk_level`/`zone_id`/`monitoring_area_id` all populated; every other status always has the five score/level fields NULL. `ck_hotspot_risk_evaluation_zone_requires_area` additionally forbids a `zone_id` without its owning `monitoring_area_id`. `ck_hotspot_risk_evaluation_requires_full_evaluation_true` is the database-level mirror of the Phase 2.9B/3A never-drop guarantee — `requires_full_evaluation` is never anything but true.

No update or delete method exists anywhere in `HotspotRiskEvaluationRepository` — every row, once written, is immutable and permanent.

### Idempotency and the input fingerprint

`UNIQUE (hotspot_id, policy_id, input_fingerprint)` is the actual database-level enforcement of idempotency. `input_fingerprint` (`app/services/risk_input_fingerprint.py`) is a 64-character lowercase SHA-256 hex digest over every fact capable of changing the persisted row: hotspot identity and detection inputs, the snapshotted policy's identity/values/bands, scope status, selected area/zone ids, base score/zone adjustment, heat-source evaluation facts, confirmed-normal source ids, valid permission ids, and `requires_full_evaluation`. Re-evaluating the same hotspot with identical canonical inputs always resolves to the existing row; a changed policy or a changed classification input always produces a different digest and therefore a new append-only row.

A concurrent duplicate insert (two sessions racing the same identity) is recovered the same way `HotspotRepository.add_hotspot()` already handles the `dedup_fingerprint` race: a nested `SAVEPOINT` insert, and on `IntegrityError`, a re-select by the exact unique identity, returning the winner rather than raising.

### Transactions

`HotspotRiskEvaluationRepository` only ever flushes. `HotspotRiskEvaluationService` owns every commit/rollback: each hotspot's evaluation is its own success/failure unit — exactly one commit on success (whether newly inserted or an idempotent/race-recovered existing row), exactly one rollback on an unexpected `SQLAlchemyError`, always re-raised as a sanitized `HotspotRiskEvaluationPersistenceError` that never carries raw driver text.

### Still not in scope

No API/router, no worker/scheduler integration, no alert or notification code, no `fire_event`/`fire_alert`/`fire_verification`/`ai_analysis_result` table. Phase 3B2 is migration, model, repository, fingerprint utility, and integration service only.

## Phase 3B3 — Risk Evaluation Worker and Backfill

Phase 3B3 adds a **dedicated, restart-safe risk-evaluation worker** and an explicit backfill mode, both built entirely on the committed Phase 3B2 `HotspotRiskEvaluationService`. It does not add an API, FastAPI startup task, frontend, alert, notification, FIRMS request, or new risk-scoring rule.

### A separate worker, never the FIRMS worker

`app/workers/risk_evaluation_worker.py` is a standalone entry point (`python -m app.workers.risk_evaluation_worker`) — never embedded in or imported by `app/workers/worker_runner.py` (the FIRMS ingestion worker), never started automatically from the application's own startup, and built without APScheduler, Celery, Redis, or any distributed queue. Unlike the FIRMS worker, every step here is synchronous database work — `HotspotRiskEvaluationService` performs no network I/O — so this worker uses no `asyncio` at all.

Three modes: `--once` (exactly one incremental cycle), `--backfill` (one sweep of all eligible hotspots, optionally bounded by `--max-hotspots`), and the default long-running interval loop (sequential, incremental, never overlapping — exactly one `run_cycle_fn(...)` call in flight at a time).

### `risk_evaluation_worker_status`

Created by migration `0010`. A dedicated singleton-row status table, deliberately never `provider_sync_status` — risk evaluation is not a provider synchronization operation. `worker_name` is the primary key (the one well-known row is `app.core.constants.RISK_EVALUATION_WORKER_NAME`). Unlike `provider_sync_status` (which reuses `updated_at` as its own heartbeat), this table has a column distinct from `updated_at`: `heartbeat_at` is the domain-specific "is this claim still alive" signal, set at claim time and again after every completed batch.

### Atomic claim and stale recovery

`RiskEvaluationWorkerStatusRepository.try_claim()` is one guarded `UPDATE`, never `SELECT`-then-`UPDATE`: it succeeds only when `is_enabled = true` **and** (`is_running = false` **or** `heartbeat_at` is older than the stale threshold, `max(interval_minutes * 3, 60)` minutes — mirroring `provider_sync_status`'s identical formula in shape only, via its own separate constants). A disabled row can never be claimed regardless of `is_running`/`heartbeat_at`. `initialize_if_absent()` is race-safe for concurrent first creation of the singleton row (a nested-transaction insert, re-selecting the winner on `IntegrityError`), and every terminal path (success, partial failure, complete failure, configuration failure, or an unexpected exception) always releases the claim (`is_running` back to `false`) via `finalize()`.

### Candidate selection

`RiskEvaluationCandidateRepository` is narrowly-scoped and read-only — never a change to FIRMS ingestion behavior. Both `list_incremental_candidates()` (excludes hotspots already evaluated under the currently active `policy_id`) and `list_backfill_candidates()` (every hotspot, regardless of prior evaluation) use keyset pagination (`WHERE hotspot_id > :after_hotspot_id ORDER BY hotspot_id ASC LIMIT :batch_size`), never growing `OFFSET`. Backfill relies entirely on Phase 3B2's own fingerprint/idempotency guarantee — an unchanged hotspot re-resolves to its existing row, a changed one produces a new append-only row — never on this repository excluding already-evaluated hotspots.

### Policy loaded exactly once per cycle

`HotspotRiskEvaluationService.evaluate_many()` gained one smallest-additive parameter, `policy_snapshot` (default `None`, preserving its original Phase 3B2 behavior exactly), plus a public `load_active_policy_snapshot()` wrapper. `RiskEvaluationCycleOrchestrator.run_cycle()` calls `load_active_policy_snapshot()` once immediately after claiming, then passes that identical `(RiskScoringPolicyRecord, RiskScoringPolicy)` snapshot into every subsequent `evaluate_many([hotspot_id], policy_snapshot=snapshot)` call for the rest of that cycle — never reloaded per batch or per hotspot. A missing or invalid active policy aborts the cycle (`configuration_error`, mapped to `last_status='failed'` with `consecutive_failures` incremented) before any candidate is even selected.

### Per-hotspot fault isolation, cycle-wide abort on the unexpected

Each candidate within a selected batch is evaluated via its own `evaluate_many([hotspot_id], ...)` call, so an isolated per-hotspot domain/operational failure (`HotspotRiskEvaluationPersistenceError`, `HotspotNotFoundForEvaluationError`) never aborts the rest of the batch or cycle — the cycle continues and reports `partial_failure`. Any other, unexpected exception is deliberately **not** caught per-hotspot — it aborts the whole cycle safely (rolled back, claim released, re-raised) rather than continuing past a failure this orchestrator cannot reliably isolate. A `configuration_error`/`outside_monitoring_scope` evaluation outcome is not an exception at all — `evaluate_many()` returns it normally, so it counts as successfully processed.

### Cycle outcome classification

An empty candidate set is `success` with `last_success_at` preserved (no real work happened), mirroring `HotspotIngestionOrchestrator`'s identical "no eligible monitoring area" precedent. Otherwise: zero failures is `success`; some failures with at least one success is `partial_failure`; all failures is `failed` (`consecutive_failures` incremented, `last_success_at` preserved). `next_scheduled_at` is always `now + RISK_EVALUATION_INTERVAL_MINUTES`, deterministic from the orchestrator's injected/current clock. A heartbeat is recorded once per completed batch, never per hotspot.

### CLI and exit codes

`--once`, `--backfill` (mutually exclusive), `--batch-size`, `--interval-minutes`, and an optional bounded `--max-hotspots` are all validated before any orchestrator is built. Exit codes are deliberately **not** identical to `app/workers/worker_runner.py`'s own contract: `0` = success, empty success, *or* `skipped_already_running`; `1` = partial/operational failure; `2` = configuration failure; `3` = a clean SIGINT/SIGTERM shutdown, always, in every mode — including `--once`/`--backfill`, since a long `--backfill` sweep benefits from clean interruption just as much as the long-running loop does. Because every step in this worker is synchronous, the orchestrator's own generic exception handling already releases the claim before a shutdown signal's `ShutdownRequested` propagates, so there is no "shutdown mid-network-call leaves an abandoned claim" gap the way there is in the FIRMS worker.

### Still not in scope

No API/router, no alert or notification code, no FIRMS ingestion change, no new Phase 3A scoring rule. Phase 3B3 is migration, model, repository (worker-status and candidate selection), the smallest-additive Phase 3B2 service change, cycle orchestrator, and CLI entry point only.
