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
