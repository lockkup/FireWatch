REQUIRED_DATABASE_NAME = "firewatch_db"

# Risk score scale documented in README.md section 10 (0-29 low ... 85-100 critical).
RISK_SCORE_MIN = 0
RISK_SCORE_MAX = 100

# Column length limits for area_type (README.md section 15).
AREA_TYPE_CODE_MAX_LENGTH = 50
AREA_TYPE_NAME_MAX_LENGTH = 100
AREA_TYPE_MAP_COLOR_MAX_LENGTH = 20
AREA_TYPE_ALERT_ACTION_MAX_LENGTH = 100

# Column length limits for monitoring_area (README.md section 15).
MONITORING_AREA_CODE_MAX_LENGTH = 50
MONITORING_AREA_NAME_MAX_LENGTH = 150
MONITORING_AREA_PROVINCE_NAME_MAX_LENGTH = 100
MONITORING_AREA_DISTRICT_NAME_MAX_LENGTH = 100

# buffer_meter is a distance in meters and must not be negative.
MONITORING_AREA_BUFFER_METER_MIN = 0

# Column length limits for monitoring_area boundary provenance fields
# (Phase 2.1 real satellite hotspot data foundation). boundary_version
# holds a lowercase SHA-256 hex digest (Phase 2.6) -- 64 characters,
# matching DEDUP_FINGERPRINT_LENGTH/SESSION_TOKEN_HASH_LENGTH below.
# Widened from 50 to 64 by migration 0005_expand_boundary_version.
MONITORING_AREA_BOUNDARY_SOURCE_MAX_LENGTH = 150
MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH = 64

# Column length limits for hotspot_ingestion_run, provider_sync_status, and
# satellite_hotspot (Phase 2.1 real satellite hotspot data foundation).
PROVIDER_NAME_MAX_LENGTH = 50
SOURCE_DATASET_MAX_LENGTH = 100
PROVIDER_DETECTION_ID_MAX_LENGTH = 100
SATELLITE_MAX_LENGTH = 50
INSTRUMENT_MAX_LENGTH = 50
ACQUISITION_TIME_RAW_MAX_LENGTH = 20
CONFIDENCE_RAW_MAX_LENGTH = 20
DAY_NIGHT_MAX_LENGTH = 1
PROVIDER_VERSION_MAX_LENGTH = 20
DEDUP_FINGERPRINT_LENGTH = 64  # SHA-256 hex digest length

# Allowed status/trigger values, shared by SQLAlchemy CHECK constraints and
# Pydantic response schemas so each value list is defined exactly once.
INGESTION_STATUS_MAX_LENGTH = 20
TRIGGER_TYPE_MAX_LENGTH = 20
INGESTION_TRIGGER_TYPES: tuple[str, ...] = ("scheduled", "manual")
INGESTION_RUN_STATUSES: tuple[str, ...] = ("running", "success", "partial_failure", "failed")
PROVIDER_SYNC_STATUSES: tuple[str, ...] = ("never_run", "success", "partial_failure", "failed")

# Stale-claim recovery threshold (Phase 2.8A -- Automated FIRMS Ingestion
# Orchestration). A second worker may recover an abandoned
# provider_sync_status.is_running=True claim only once its updated_at
# heartbeat is older than max(interval * MULTIPLIER, MINIMUM_MINUTES) --
# see app/repositories/provider_sync_status_repository.py. Single-MySQL
# -instance pilot assumption only; this is ordinary row-level locking
# during one guarded UPDATE, never a distributed lock.
PROVIDER_SYNC_STALE_THRESHOLD_MULTIPLIER = 3
PROVIDER_SYNC_STALE_THRESHOLD_MINIMUM_MINUTES = 60

# Allowed day/night indicator values for satellite_hotspot, shared by the
# CHECK constraint and the Pydantic response schema (Phase 2.1 correction).
SATELLITE_HOTSPOT_DAY_NIGHT_VALUES: tuple[str, ...] = ("D", "N")

# Column length limits for app_user (Phase 2.4a — Authentication Foundation).
APP_USER_USERNAME_MAX_LENGTH = 50
APP_USER_EMAIL_MAX_LENGTH = 255
# Argon2id hash strings (as produced by pwdlib's PasswordHash.recommended())
# are well under 255 characters; this leaves headroom for any modern PHC
# string format without being unbounded.
APP_USER_PASSWORD_HASH_MAX_LENGTH = 255
APP_USER_ROLE_MAX_LENGTH = 20
# Stored and validated here only -- general role-based endpoint
# authorization is Phase 2.4b's responsibility, not this phase's.
APP_USER_ROLES: tuple[str, ...] = ("admin", "operator", "field_officer", "viewer")

# Password policy (Phase 2.4a). Length-based only -- no mandatory
# composition rules, matching current best-practice guidance.
APP_USER_PASSWORD_MIN_LENGTH = 12
APP_USER_PASSWORD_MAX_LENGTH = 128

# Column length limits for user_session (Phase 2.4a).
SESSION_TOKEN_HASH_LENGTH = 64  # SHA-256 hex digest length
USER_SESSION_USER_AGENT_MAX_LENGTH = 255
USER_SESSION_IP_ADDRESS_MAX_LENGTH = 45  # IPv6-safe (e.g. fully expanded form)

# Column length limits for audit_log (Phase 2.4c — Audit Logging).
AUDIT_LOG_ACTION_MAX_LENGTH = 100
AUDIT_LOG_RESOURCE_TYPE_MAX_LENGTH = 50
AUDIT_LOG_RESOURCE_ID_MAX_LENGTH = 64
AUDIT_LOG_REQUEST_ID_MAX_LENGTH = 64
AUDIT_LOG_HTTP_METHOD_MAX_LENGTH = 10
AUDIT_LOG_ROUTE_MAX_LENGTH = 255
AUDIT_LOG_RESULT_MAX_LENGTH = 20
AUDIT_LOG_SOURCE_IP_MAX_LENGTH = 45
AUDIT_LOG_USER_AGENT_MAX_LENGTH = 255

# Shared by the audit_log CHECK constraint and AuditService.
AUDIT_LOG_RESULTS: tuple[str, ...] = ("success", "failure")

# Column length limits and allowed values for monitoring_zone (Phase 2.7A
# -- Monitoring Zone Management and Classification). zone_name is a
# display label only -- no uniqueness constraint (see
# app/models/monitoring_zone.py).
MONITORING_ZONE_NAME_MAX_LENGTH = 150
MONITORING_ZONE_ALERT_ACTION_MAX_LENGTH = 100

# geometry_type is shared by the SQLAlchemy CHECK constraint and the
# Pydantic schema, same pattern as INGESTION_TRIGGER_TYPES above. "point"
# is deferred to Phase 2.9 and must never appear here (see
# app/services/zone_classification_service.py's UnsupportedZoneTypeError).
MONITORING_ZONE_GEOMETRY_TYPE_MAX_LENGTH = 20
MONITORING_ZONE_GEOMETRY_TYPES: tuple[str, ...] = ("polygon", "circle", "line")

# geometry_version holds a lowercase SHA-256 hex digest (Phase 2.7A),
# matching DEDUP_FINGERPRINT_LENGTH/SESSION_TOKEN_HASH_LENGTH/
# MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH above -- always exactly 64
# characters, never null (unlike monitoring_area's boundary_version,
# zone geometry is supplied at creation time, not imported later).
MONITORING_ZONE_GEOMETRY_VERSION_LENGTH = 64

# center_latitude/center_longitude are required for every zone
# regardless of geometry_type (the zone's representative point: the
# circle center, or the canonical geometry's centroid for polygon/line)
# -- same range convention as satellite_hotspot's latitude/longitude.
MONITORING_ZONE_LATITUDE_MIN = -90
MONITORING_ZONE_LATITUDE_MAX = 90
MONITORING_ZONE_LONGITUDE_MIN = -180
MONITORING_ZONE_LONGITUDE_MAX = 180

# risk_score_adjustment is a signed delta (unlike area_type's absolute
# 0-100 default_risk_score) -- a zone may reduce risk (e.g. a cleared
# firebreak) as well as increase it. Range approved 2026-07-22.
ZONE_RISK_SCORE_ADJUSTMENT_MIN = -100
ZONE_RISK_SCORE_ADJUSTMENT_MAX = 100

# Column length limits and allowed values for permanent_heat_source
# (Phase 2.9A -- Known Heat Source and Burn Permission Persistence
# Foundation). latitude/longitude/radius_meter reuse monitoring_zone's
# own Numeric precision (see app/models/monitoring_zone.py) --
# center_latitude/center_longitude are Numeric(9,6) and radius_meter is
# Numeric(10,2); normal_frp_min/normal_frp_max reuse
# satellite_hotspot.frp's Numeric(8,2) precision.
PERMANENT_HEAT_SOURCE_NAME_MAX_LENGTH = 150
PERMANENT_HEAT_SOURCE_TYPE_MAX_LENGTH = 30
PERMANENT_HEAT_SOURCE_TYPES: tuple[str, ...] = (
    "factory",
    "incinerator",
    "waste_site",
    "regular_burn_point",
    "other",
)

# Column length limits and allowed values for burn_permission (Phase
# 2.9A). 'future' and 'expired' are deliberately never members of
# BURN_PERMISSION_STATUSES -- both are derived from
# start_datetime/end_datetime at query time, never stored (see
# app/repositories/burn_permission_repository.py).
BURN_PERMISSION_APPROVAL_REFERENCE_MAX_LENGTH = 100
BURN_PERMISSION_TYPE_MAX_LENGTH = 50
BURN_PERMISSION_RESPONSIBLE_NAME_MAX_LENGTH = 150
BURN_PERMISSION_CONTACT_PHONE_MAX_LENGTH = 20
BURN_PERMISSION_STATUS_MAX_LENGTH = 20
BURN_PERMISSION_STATUSES: tuple[str, ...] = ("pending", "approved", "revoked", "cancelled")

# Column length limits and generated-column constant for
# risk_scoring_policy / risk_scoring_policy_band (Phase 3B1 -- Risk
# Scoring Policy Persistence Foundation). A stored policy's own
# score_min/score_max/adjustment values are validated only for internal
# consistency (min <= max, adjustments non-positive) at both the
# database CHECK constraints and RiskScoringPolicyService -- RISK_SCORE_MIN/
# RISK_SCORE_MAX above already define the Phase 3A v1 scale and are
# deliberately not duplicated here as a second "the" min/max pair.
RISK_SCORING_POLICY_VERSION_MAX_LENGTH = 50
RISK_SCORING_POLICY_BAND_NAME_MAX_LENGTH = 20

# The single value active_policy_slot takes for an active policy row --
# an inactive row's slot is always NULL. Every equality comparison
# against this generated column (repository queries, the migration's
# own CASE expression) must use this exact literal.
RISK_SCORING_POLICY_ACTIVE_SLOT_VALUE = 1

# Column length limits and allowed values for hotspot_risk_evaluation
# (Phase 3B2 -- Hotspot Risk Evaluation Persistence and Integration).
# policy_version reuses RISK_SCORING_POLICY_VERSION_MAX_LENGTH above (the
# same versioned-policy identity, snapshotted at evaluation time) --
# deliberately not duplicated as a second "the" policy-version length.
HOTSPOT_RISK_EVALUATION_STATUS_MAX_LENGTH = 30
HOTSPOT_RISK_EVALUATION_STATUSES: tuple[str, ...] = (
    "scored",
    "outside_monitoring_scope",
    "configuration_error",
)
# risk_level's vocabulary is deliberately NOT a fixed CHECK-constrained
# set (see docs/risk-scoring.md -- a future policy version may introduce
# a different band name) -- only its column length is constrained here.
HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH = 20

# SHA-256 hex digest length, matching DEDUP_FINGERPRINT_LENGTH /
# MONITORING_ZONE_GEOMETRY_VERSION_LENGTH / SESSION_TOKEN_HASH_LENGTH
# above -- a separate constant per fingerprint domain (never shared)
# even though the value is identical.
HOTSPOT_RISK_EVALUATION_INPUT_FINGERPRINT_LENGTH = 64

# Scope-resolution reason codes resolved entirely at the Phase 3B2
# integration-service level, before app.rules.risk_rule_engine is ever
# invoked -- a hotspot outside every active monitoring area, or inside
# one with no matching zone, is never handed to the Phase 3A engine at
# all (there is no scoring concept for a hotspot with no zone). A
# monitoring-zone priority tie is deliberately NOT listed here -- that
# configuration_error is routed through risk_rule_engine's own existing
# CONFIG_ERROR_ZONE_PRIORITY_TIE / "zone_priority_tie" reason code (see
# hotspot_risk_evaluation_service.py), reusing the Phase 3A engine's
# already-approved vocabulary instead of introducing a second, competing
# name for the same condition.
REASON_OUTSIDE_ALL_MONITORING_AREAS = "outside_all_monitoring_areas"
REASON_NO_MATCHING_ZONE = "no_matching_zone"
REASON_AMBIGUOUS_MONITORING_AREA = "ambiguous_monitoring_area"

# risk_evaluation_worker_status (Phase 3B3 -- Risk Evaluation Worker and
# Backfill). A dedicated singleton-row status table -- deliberately never
# provider_sync_status, since risk evaluation is not a provider
# synchronization operation (approved Phase 3B3 architecture decision 2).
# worker_name is this project's one well-known row's fixed identity, the
# same "single fixed row" shape as provider_sync_status.provider="NASA_FIRMS"
# (see app.integrations.firms.client.PROVIDER_NAME) but for this separate
# domain.
RISK_EVALUATION_WORKER_NAME_MAX_LENGTH = 50
RISK_EVALUATION_WORKER_NAME = "risk_evaluation"
RISK_EVALUATION_WORKER_STATUS_MAX_LENGTH = 20
# Deliberately a separate tuple from PROVIDER_SYNC_STATUSES even though the
# values are identical strings -- never shared across domains, matching
# this project's existing per-domain-constant convention (see e.g.
# RISK_SCORING_POLICY_VERSION_MAX_LENGTH's own comment above).
RISK_EVALUATION_WORKER_STATUSES: tuple[str, ...] = (
    "never_run",
    "success",
    "partial_failure",
    "failed",
)

# Stale-claim recovery threshold for risk_evaluation_worker_status,
# mirroring PROVIDER_SYNC_STALE_THRESHOLD_MULTIPLIER/_MINIMUM_MINUTES
# above in formula only -- a separate constant pair, never shared, since
# the two workers are independently configurable and independently
# claimed. Single-MySQL-instance pilot assumption only, same as the FIRMS
# worker's identical threshold (see
# app/repositories/risk_evaluation_worker_status_repository.py).
RISK_EVALUATION_STALE_THRESHOLD_MULTIPLIER = 3
RISK_EVALUATION_STALE_THRESHOLD_MINIMUM_MINUTES = 60

# Column length limits and allowed values for fire_alert (Phase 3C --
# Fire Alert Generation and Persistence). alert_type has exactly one
# allowed value today ("fire_risk") but is still modeled as a
# CHECK-constrained column (never a hardcoded literal only in Python)
# so a future alert type never silently bypasses database-level
# validation. severity is deliberately a strict subset of
# HOTSPOT_RISK_EVALUATION_RISK_LEVEL_MAX_LENGTH's broader risk_level
# vocabulary -- only "high"/"critical" risk levels ever produce a fire
# alert (approved Phase 3C eligibility policy, phase3c-v1).
FIRE_ALERT_TYPE_MAX_LENGTH = 20
FIRE_ALERT_TYPES: tuple[str, ...] = ("fire_risk",)
FIRE_ALERT_TYPE_FIRE_RISK = "fire_risk"

FIRE_ALERT_SEVERITY_MAX_LENGTH = 20
FIRE_ALERT_SEVERITIES: tuple[str, ...] = ("high", "critical")
FIRE_ALERT_SEVERITY_CRITICAL = "critical"

# alert_status's lifecycle vocabulary is intentionally broader than what
# Phase 3C ever writes -- every alert this phase creates is "open"; no
# lifecycle-mutation method (acknowledge/resolve) exists anywhere in
# this phase. "acknowledged"/"resolved" are reserved column values only,
# for a later phase to implement.
FIRE_ALERT_STATUS_MAX_LENGTH = 20
FIRE_ALERT_STATUSES: tuple[str, ...] = ("open", "acknowledged", "resolved")
FIRE_ALERT_STATUS_OPEN = "open"

# generation_policy_version reuses RISK_SCORING_POLICY_VERSION_MAX_LENGTH's
# own length convention -- a separate constant, never shared, since this
# is a distinct versioned-policy domain (see
# app/services/alert_eligibility_policy.py's own
# ALERT_ELIGIBILITY_POLICY_VERSION = "phase3c-v1").
FIRE_ALERT_GENERATION_POLICY_VERSION_MAX_LENGTH = 50

# alert_generation_worker_status (Phase 3C). A dedicated singleton-row
# status table, never risk_evaluation_worker_status or
# provider_sync_status -- alert generation is its own separate pipeline,
# deliberately decoupled from the risk-evaluation transaction so a
# persisted evaluation can always be retried later if alert creation
# fails (approved Phase 3C architecture decision 1).
ALERT_GENERATION_WORKER_NAME_MAX_LENGTH = 50
ALERT_GENERATION_WORKER_NAME = "alert_generation"
ALERT_GENERATION_WORKER_STATUS_MAX_LENGTH = 20
ALERT_GENERATION_WORKER_STATUSES: tuple[str, ...] = (
    "never_run",
    "success",
    "partial_failure",
    "failed",
)

# Stale-claim recovery threshold for alert_generation_worker_status,
# mirroring RISK_EVALUATION_STALE_THRESHOLD_MULTIPLIER/_MINIMUM_MINUTES
# above in formula only -- a separate constant pair, never shared.
ALERT_GENERATION_STALE_THRESHOLD_MULTIPLIER = 3
ALERT_GENERATION_STALE_THRESHOLD_MINIMUM_MINUTES = 60

# fire_alert lifecycle management (Phase 3D -- Fire Alert Query and
# Lifecycle Management API). FIRE_ALERT_STATUSES above already defines
# the full status vocabulary this transition matrix operates over; these
# are the only three transitions FireAlertManagementService ever allows
# -- see app/services/fire_alert_management_service.py.
FIRE_ALERT_STATUS_ACKNOWLEDGED = "acknowledged"
FIRE_ALERT_STATUS_RESOLVED = "resolved"
FIRE_ALERT_ALLOWED_TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        (FIRE_ALERT_STATUS_OPEN, FIRE_ALERT_STATUS_ACKNOWLEDGED),
        (FIRE_ALERT_STATUS_OPEN, FIRE_ALERT_STATUS_RESOLVED),
        (FIRE_ALERT_STATUS_ACKNOWLEDGED, FIRE_ALERT_STATUS_RESOLVED),
    }
)

# Column length limits and allowed values for fire_alert_verification
# (Phase 4F1 -- Field Verification Backend Foundation). A verification
# is a human observation submitted against an existing fire_alert row --
# deliberately its own table/domain, entirely separate from
# fire_alert.alert_status and its Phase 3D acknowledge/resolve lifecycle
# (see app/models/fire_alert_verification.py).
FIRE_ALERT_VERIFICATION_OUTCOME_MAX_LENGTH = 30
FIRE_ALERT_VERIFICATION_OUTCOMES: tuple[str, ...] = (
    "confirmed_fire",
    "no_fire",
    "inconclusive",
)
FIRE_ALERT_VERIFICATION_OUTCOME_CONFIRMED_FIRE = "confirmed_fire"
FIRE_ALERT_VERIFICATION_OUTCOME_NO_FIRE = "no_fire"
FIRE_ALERT_VERIFICATION_OUTCOME_INCONCLUSIVE = "inconclusive"

FIRE_ALERT_VERIFICATION_OBSERVATION_METHOD_MAX_LENGTH = 30
FIRE_ALERT_VERIFICATION_OBSERVATION_METHODS: tuple[str, ...] = (
    "field_visit",
    "phone_report",
    "remote_review",
    "other",
)

# review_status's lifecycle: 'pending_review' is the only non-terminal
# state -- FireAlertVerificationService never allows a transition out of
# 'approved' or 'rejected' (both terminal). A rejected row is preserved
# forever; a new submission is allowed afterward (a fresh row, never an
# edit of the rejected one) -- see
# app/services/fire_alert_verification_service.py.
FIRE_ALERT_VERIFICATION_REVIEW_STATUS_MAX_LENGTH = 30
FIRE_ALERT_VERIFICATION_REVIEW_STATUSES: tuple[str, ...] = (
    "pending_review",
    "approved",
    "rejected",
)
FIRE_ALERT_VERIFICATION_REVIEW_STATUS_PENDING = "pending_review"
FIRE_ALERT_VERIFICATION_REVIEW_STATUS_APPROVED = "approved"
FIRE_ALERT_VERIFICATION_REVIEW_STATUS_REJECTED = "rejected"

# Bounded free-text columns -- never an unbounded TEXT type, matching
# this project's existing column-length convention. Neither column is
# ever logged or included in audit metadata (Phase 4F1 section K).
FIRE_ALERT_VERIFICATION_NOTE_MAX_LENGTH = 1000

# Training-label eligibility is derived only from (review_status,
# outcome) -- never persisted as its own column (Phase 4F1 section F:
# "Do not persist redundant training-label state"). Exactly these two
# combinations are eligible; every other combination (pending_review,
# rejected, or approved + inconclusive) is not eligible and has a null
# training_label -- see app/schemas/fire_alert_verification.py.
FIRE_ALERT_VERIFICATION_TRAINING_LABEL_POSITIVE = "positive"
FIRE_ALERT_VERIFICATION_TRAINING_LABEL_NEGATIVE = "negative"
