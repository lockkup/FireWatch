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
# (Phase 2.1 real satellite hotspot data foundation).
MONITORING_AREA_BOUNDARY_SOURCE_MAX_LENGTH = 150
MONITORING_AREA_BOUNDARY_VERSION_MAX_LENGTH = 50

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

# Allowed day/night indicator values for satellite_hotspot, shared by the
# CHECK constraint and the Pydantic response schema (Phase 2.1 correction).
SATELLITE_HOTSPOT_DAY_NIGHT_VALUES: tuple[str, ...] = ("D", "N")
