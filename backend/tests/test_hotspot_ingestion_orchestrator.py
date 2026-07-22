import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.integrations.firms.exceptions import FirmsConfigurationError, FirmsRequestError
from app.integrations.firms.models import BoundingBox, ParsedFirmsCsv
from app.services.hotspot_exceptions import HotspotPersistenceError
from app.services.hotspot_import_service import HotspotImportResult
from app.services.hotspot_ingestion_orchestrator import HotspotIngestionOrchestrator

# ---- Orchestrator tests only. Every dependency (provider_sync_status
# repository, monitoring-area repository, FirmsClient, HotspotImportService)
# is a small hand-written fake injected through the constructor -- no
# real database, no real network request, no real FirmsClient, no
# real HotspotRepository. asyncio.run() is used to invoke the async
# run_cycle() from plain sync test functions, matching this project's
# existing test_firms_client.py convention.

_SQUARE_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[100.0, 19.0], [100.2, 19.0], [100.2, 19.2], [100.0, 19.2], [100.0, 19.0]]],
}
_OTHER_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[101.0, 20.0], [101.2, 20.0], [101.2, 20.2], [101.0, 20.2], [101.0, 20.0]]],
}


class FakeDb:
    def __init__(self) -> None:
        self.commit_count = 0
        self.rollback_count = 0

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1


class FakeProviderSyncStatusRepository:
    def __init__(
        self,
        *,
        is_enabled: bool = True,
        is_running: bool = False,
        updated_at: datetime | None = None,
        last_success_at: datetime | None = None,
        consecutive_failures: int = 0,
        claim_result: bool = True,
    ) -> None:
        self.row = SimpleNamespace(
            provider="NASA_FIRMS",
            is_enabled=is_enabled,
            is_running=is_running,
            updated_at=updated_at or datetime(2026, 1, 1, 0, 0, 0),
            last_success_at=last_success_at,
            consecutive_failures=consecutive_failures,
        )
        self.claim_result = claim_result
        self.claim_calls: list[dict] = []
        self.heartbeat_calls: list[datetime] = []
        self.finalize_calls: list[dict] = []

    def initialize_if_absent(self, provider: str):
        return self.row

    def try_claim(self, provider: str, *, now, stale_before) -> bool:
        self.claim_calls.append({"now": now, "stale_before": stale_before})
        return self.claim_result

    def heartbeat(self, provider: str, *, now) -> None:
        self.heartbeat_calls.append(now)

    def finalize(self, provider: str, **kwargs) -> None:
        self.finalize_calls.append(kwargs)


class FakeMonitoringAreaRepository:
    def __init__(self, areas: list) -> None:
        self._areas = areas

    def list_active_with_boundary(self) -> list:
        return self._areas


def _make_area(monitoring_area_id: int, boundary_geojson: dict):
    return SimpleNamespace(monitoring_area_id=monitoring_area_id, boundary_geojson=boundary_geojson)


class FakeFirmsClient:
    def __init__(
        self,
        *,
        responses: dict | None = None,
        exceptions: dict | None = None,
        fail_on_call_numbers: dict[int, Exception] | None = None,
    ) -> None:
        self.calls: list[tuple] = []
        self._responses = responses or {}
        self._exceptions = exceptions or {}
        # 1-based call-number -> exception, for tests that need only the
        # Nth call (regardless of source/area) to fail -- e.g. proving
        # later units still run after an earlier one fails.
        self._fail_on_call_numbers = fail_on_call_numbers or {}

    async def fetch_area_csv(self, *, source, bbox, day_range=None, start_date=None):
        self.calls.append((source, bbox))
        call_number = len(self.calls)
        if call_number in self._fail_on_call_numbers:
            raise self._fail_on_call_numbers[call_number]
        if source in self._exceptions:
            raise self._exceptions[source]
        return self._responses.get(source, ParsedFirmsCsv())


class FakeHotspotImportService:
    def __init__(self, *, result=None, exception: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self._result = result or HotspotImportResult(
            run_id=1, status="success", fetched=0, inserted=0, updated=0, duplicate=0
        )
        self._exception = exception

    def import_detections(self, **kwargs):
        self.calls.append(kwargs)
        if self._exception is not None:
            raise self._exception
        return self._result


def _settings(**overrides) -> Settings:
    defaults = dict(
        DATABASE_NAME="firewatch_db",
        DATABASE_URL="mysql+pymysql://user:pw@127.0.0.1:3306/firewatch_db",
        FIRMS_SOURCES="VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT",
        HOTSPOT_FETCH_INTERVAL_MINUTES=30,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _build_orchestrator(
    *,
    areas=None,
    sync_status=None,
    firms_client=None,
    hotspot_import=None,
    settings=None,
    now=None,
):
    db = FakeDb()
    sync_status = sync_status or FakeProviderSyncStatusRepository()
    monitoring_areas = FakeMonitoringAreaRepository(areas if areas is not None else [])
    firms_client = firms_client or FakeFirmsClient()
    hotspot_import = hotspot_import or FakeHotspotImportService()
    now_fn = (lambda: now) if now is not None else None

    kwargs = dict(
        settings=settings or _settings(),
        provider_sync_status_repository=sync_status,
        monitoring_area_repository=monitoring_areas,
        firms_client=firms_client,
        hotspot_import_service=hotspot_import,
    )
    if now_fn is not None:
        kwargs["now_fn"] = now_fn

    orchestrator = HotspotIngestionOrchestrator(db, **kwargs)
    return orchestrator, db, sync_status, firms_client, hotspot_import


def _run(orchestrator):
    return asyncio.run(orchestrator.run_cycle())


_NOW = datetime(2026, 1, 1, 12, 0, 0)


# ---- full success -------------------------------------------------------


def test_full_success_single_area_single_source():
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area], settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"), now=_NOW
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "success"
    assert result.units_attempted == 1
    assert result.units_succeeded == 1
    assert result.units_failed == 0
    assert len(firms_client.calls) == 1
    assert len(hotspot_import.calls) == 1
    assert sync_status.finalize_calls[-1]["last_status"] == "success"
    assert sync_status.finalize_calls[-1]["last_success_at"] == _NOW
    assert sync_status.finalize_calls[-1]["consecutive_failures"] == 0


def test_duplicate_only_import_remains_successful():
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    all_duplicates_result = HotspotImportResult(
        run_id=1, status="success", fetched=5, inserted=0, updated=0, duplicate=5
    )
    orchestrator, *_rest = _build_orchestrator(
        areas=[area],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
        hotspot_import=FakeHotspotImportService(result=all_duplicates_result),
        now=_NOW,
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "success"
    assert result.units_succeeded == 1


# ---- no eligible areas / disabled provider ----------------------------


def test_no_eligible_areas_returns_success_no_op():
    previous_success = datetime(2025, 12, 31, 8, 0)
    sync_status = FakeProviderSyncStatusRepository(last_success_at=previous_success)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[], sync_status=sync_status, now=_NOW
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "success"
    assert result.units_attempted == 0
    assert len(firms_client.calls) == 0
    assert len(hotspot_import.calls) == 0
    assert sync_status.finalize_calls[-1]["last_status"] == "success"
    assert sync_status.finalize_calls[-1]["last_success_at"] == previous_success  # unchanged
    assert sync_status.finalize_calls[-1]["consecutive_failures"] == 0


def test_provider_disabled_returns_success_without_claim_or_network():
    sync_status = FakeProviderSyncStatusRepository(is_enabled=False)
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area], sync_status=sync_status, now=_NOW
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "success"
    assert sync_status.claim_calls == []  # never even attempted the claim
    assert len(firms_client.calls) == 0
    assert sync_status.finalize_calls[-1]["last_status"] == "success"


def test_already_running_returns_skipped_without_network():
    sync_status = FakeProviderSyncStatusRepository(claim_result=False)
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area], sync_status=sync_status, now=_NOW
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "skipped_already_running"
    assert len(firms_client.calls) == 0
    assert len(hotspot_import.calls) == 0
    assert sync_status.finalize_calls == []  # never finalized -- another worker owns it


# ---- missing FIRMS key / configuration error ---------------------------


def test_missing_firms_key_short_circuits_remaining_units():
    area1 = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    area2 = _make_area(2, _OTHER_POLYGON_GEOJSON)
    firms_client = FakeFirmsClient(
        exceptions={"VIIRS_NOAA20_NRT": FirmsConfigurationError("FIRMS_MAP_KEY is not configured")}
    )
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area1, area2],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
        firms_client=firms_client,
        now=_NOW,
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "configuration_error"
    assert len(firms_client.calls) == 1  # never attempted area2 or a later source
    assert sync_status.finalize_calls[-1]["last_status"] == "failed"
    assert sync_status.finalize_calls[-1]["consecutive_failures"] == 1


def test_missing_firms_key_never_logs_the_key():
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    firms_client = FakeFirmsClient(
        exceptions={
            "VIIRS_NOAA20_NRT": FirmsConfigurationError(
                "FIRMS_MAP_KEY is not configured; set it before making FIRMS requests"
            )
        }
    )
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area], settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"), firms_client=firms_client, now=_NOW
    )

    result = _run(orchestrator)

    for outcome in result.outcomes:
        assert "FIRMS_MAP_KEY" not in outcome.summary


# ---- partial failure / total failure -----------------------------------


def test_one_unit_fails_and_later_units_continue():
    area1 = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    area2 = _make_area(2, _OTHER_POLYGON_GEOJSON)
    # Only the first (area1's) call fails; area2's identical source
    # string succeeds normally.
    firms_client = FakeFirmsClient(
        fail_on_call_numbers={1: FirmsRequestError("connection refused")}
    )
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area1, area2],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
        firms_client=firms_client,
        now=_NOW,
    )

    result = _run(orchestrator)

    assert result.units_attempted == 2
    assert result.units_succeeded == 1
    assert result.units_failed == 1
    assert result.runner_outcome == "partial_failure"
    assert sync_status.finalize_calls[-1]["last_status"] == "partial_failure"
    assert sync_status.finalize_calls[-1]["last_success_at"] == _NOW
    assert sync_status.finalize_calls[-1]["consecutive_failures"] == 0


def test_all_units_fail_returns_failed_and_preserves_last_success_at():
    previous_success = datetime(2025, 12, 31, 8, 0)
    sync_status = FakeProviderSyncStatusRepository(
        last_success_at=previous_success, consecutive_failures=1
    )
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    firms_client = FakeFirmsClient(
        exceptions={"VIIRS_NOAA20_NRT": FirmsRequestError("connection refused")}
    )
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
        sync_status=sync_status,
        firms_client=firms_client,
        now=_NOW,
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "failed"
    assert result.units_succeeded == 0
    assert sync_status.finalize_calls[-1]["last_status"] == "failed"
    assert sync_status.finalize_calls[-1]["last_success_at"] == previous_success  # unchanged
    assert sync_status.finalize_calls[-1]["consecutive_failures"] == 2


def test_hotspot_import_failure_counts_as_unit_failure():
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    hotspot_import = FakeHotspotImportService(exception=HotspotPersistenceError("db failure"))
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
        hotspot_import=hotspot_import,
        now=_NOW,
    )

    result = _run(orchestrator)

    assert result.runner_outcome == "failed"
    assert result.units_failed == 1


# ---- deterministic order / heartbeat ---------------------------------------


def test_deterministic_area_and_source_order():
    area1 = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    area2 = _make_area(2, _OTHER_POLYGON_GEOJSON)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area1, area2],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT"),
        now=_NOW,
    )

    _run(orchestrator)

    assert [call[0] for call in firms_client.calls] == [
        "VIIRS_NOAA20_NRT",
        "VIIRS_NOAA21_NRT",
        "VIIRS_NOAA20_NRT",
        "VIIRS_NOAA21_NRT",
    ]
    assert [kwargs["monitoring_area_id"] for kwargs in hotspot_import.calls] == [1, 1, 2, 2]


def test_heartbeat_after_each_unit():
    area1 = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    area2 = _make_area(2, _OTHER_POLYGON_GEOJSON)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area1, area2],
        settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT,VIIRS_NOAA21_NRT"),
        now=_NOW,
    )

    _run(orchestrator)

    assert len(sync_status.heartbeat_calls) == 4  # 2 areas x 2 sources


# ---- status always releases is_running (finalize is always called) ----


@pytest.mark.parametrize(
    "scenario",
    ["success", "no_areas", "disabled", "config_error", "partial_failure", "all_failed"],
)
def test_status_finalization_always_called_except_when_skipped(scenario):
    if scenario == "success":
        area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
        orchestrator, db, sync_status, *_ = _build_orchestrator(
            areas=[area], settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"), now=_NOW
        )
    elif scenario == "no_areas":
        orchestrator, db, sync_status, *_ = _build_orchestrator(areas=[], now=_NOW)
    elif scenario == "disabled":
        sync_status = FakeProviderSyncStatusRepository(is_enabled=False)
        orchestrator, db, sync_status, *_ = _build_orchestrator(
            areas=[], sync_status=sync_status, now=_NOW
        )
    elif scenario == "config_error":
        area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
        firms_client = FakeFirmsClient(exceptions={"VIIRS_NOAA20_NRT": FirmsConfigurationError("x")})
        orchestrator, db, sync_status, *_ = _build_orchestrator(
            areas=[area],
            settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
            firms_client=firms_client,
            now=_NOW,
        )
    elif scenario in ("partial_failure", "all_failed"):
        area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
        firms_client = FakeFirmsClient(exceptions={"VIIRS_NOAA20_NRT": FirmsRequestError("x")})
        orchestrator, db, sync_status, *_ = _build_orchestrator(
            areas=[area],
            settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"),
            firms_client=firms_client,
            now=_NOW,
        )

    _run(orchestrator)

    assert len(sync_status.finalize_calls) == 1


def test_skipped_already_running_never_calls_finalize():
    sync_status = FakeProviderSyncStatusRepository(claim_result=False)
    orchestrator, db, sync_status, *_ = _build_orchestrator(
        areas=[], sync_status=sync_status, now=_NOW
    )

    _run(orchestrator)

    assert sync_status.finalize_calls == []


# ---- transaction ownership / no hotspot monitoring_area_id assignment ------


def test_hotspot_import_service_never_wrapped_in_extra_commit_rollback():
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "hotspot_ingestion_orchestrator.py"
    ).read_text(encoding="utf-8")
    process_unit_start = source.index("async def _process_unit")
    next_def = source.index("\n    def ", process_unit_start)
    process_unit_body = source[process_unit_start:next_def]
    assert "self._db.commit()" not in process_unit_body
    assert "self._db.rollback()" not in process_unit_body


def test_never_assigns_monitoring_area_id_or_scope_on_satellite_hotspot():
    # Checks the code only -- strips the module docstring first, since
    # it legitimately explains why this is deliberately never done.
    source = (
        Path(__file__).resolve().parent.parent
        / "app"
        / "services"
        / "hotspot_ingestion_orchestrator.py"
    ).read_text(encoding="utf-8")
    first_quote = source.index('"""')
    docstring_end = source.index('"""', first_quote + 3) + 3
    code_only = source[docstring_end:]

    assert "SatelliteHotspot" not in code_only
    assert "is_within_monitoring_scope" not in code_only


# ---- no live HTTP request ---------------------------------------------


def test_no_live_http_request_possible():
    # The orchestrator only ever calls whatever firms_client it was
    # constructed with -- FakeFirmsClient here never performs network
    # I/O, proving no real HTTP request can occur in this test file.
    area = _make_area(1, _SQUARE_POLYGON_GEOJSON)
    orchestrator, db, sync_status, firms_client, hotspot_import = _build_orchestrator(
        areas=[area], settings=_settings(FIRMS_SOURCES="VIIRS_NOAA20_NRT"), now=_NOW
    )
    assert isinstance(orchestrator._firms_client, FakeFirmsClient)
    _run(orchestrator)
