from datetime import datetime

from app.models.monitoring_area import MonitoringArea
from app.models.monitoring_zone import MonitoringZone
from app.repositories.operational_map_repository import MapEventRow
from app.services.operational_map_service import OperationalMapService

# ---- Service tests only. Every dependency is a small, purpose-built
# hand-written fake implementing just the methods this service calls --
# no real engine, no real database connection, no SQLite, no MySQL, no
# Docker, matching this project's established convention (see
# tests/test_operational_dashboard_service.py), and no unittest.mock
# usage anywhere in this backend test suite.


class FakeMapRepository:
    def __init__(self, *, areas=None, zones=None, events=None, truncated=False, configuration_error_count=0):
        self.areas = areas or []
        self.zones = zones or []
        self.events = events or []
        self.truncated = truncated
        self.configuration_error_count = configuration_error_count
        self.list_map_events_calls: list[dict] = []

    def list_monitoring_areas(self):
        return self.areas

    def list_monitoring_zones(self):
        return self.zones

    def count_configuration_error_hotspots(self):
        return self.configuration_error_count

    def list_map_events(self, **kwargs):
        self.list_map_events_calls.append(kwargs)
        return self.events, self.truncated


def _area(area_id: int = 1) -> MonitoringArea:
    return MonitoringArea(
        monitoring_area_id=area_id,
        area_code=f"AREA-{area_id}",
        area_name="Area",
        province_name="Nan",
        district_name="Chaloem Phra Kiat",
        is_active=True,
    )


def _zone(zone_id: int = 1) -> MonitoringZone:
    return MonitoringZone(
        zone_id=zone_id,
        monitoring_area_id=1,
        area_type_id=1,
        zone_name="Zone",
        geometry_type="circle",
        geometry_geojson={"type": "Point", "coordinates": [100.5, 18.5]},
        geometry_version="a" * 64,
        center_latitude=18.5,
        center_longitude=100.5,
        radius_meter=500,
        is_active=True,
    )


def _event(**overrides) -> MapEventRow:
    defaults = dict(
        risk_evaluation_id=1,
        hotspot_id=1,
        monitoring_area_id=1,
        zone_id=1,
        latitude=18.5,
        longitude=100.5,
        detected_at_utc=datetime(2026, 7, 29, 6, 0, 0),
        risk_level="high",
        final_score=75,
        evaluation_status="scored",
        policy_version="phase3a-v1",
        alert_id=None,
        alert_status=None,
        alert_severity=None,
    )
    defaults.update(overrides)
    return MapEventRow(**defaults)


def _default_filter_kwargs(**overrides) -> dict:
    defaults = dict(
        monitoring_area_id=None,
        risk_level=None,
        alert_status=None,
        alert_only=False,
        detected_from=None,
        detected_to=None,
        limit=500,
    )
    defaults.update(overrides)
    return defaults


def _make_service(*, repo: FakeMapRepository, now_fn=lambda: datetime(2026, 7, 29, 9, 0, 0)):
    return OperationalMapService(db=None, repository=repo, now_fn=now_fn)


# ---- composition --------------------------------------------------------


def test_get_map_sets_generated_at_utc_from_injected_clock():
    fixed_now = datetime(2026, 7, 29, 12, 34, 56)
    repo = FakeMapRepository()
    service = _make_service(repo=repo, now_fn=lambda: fixed_now)

    result = service.get_map(**_default_filter_kwargs())

    assert result.generated_at_utc == fixed_now


def test_get_map_passes_through_areas_zones_events_unchanged():
    areas = [_area(1), _area(2)]
    zones = [_zone(1)]
    events = [_event(risk_evaluation_id=1), _event(risk_evaluation_id=2, hotspot_id=2)]
    repo = FakeMapRepository(areas=areas, zones=zones, events=events)
    service = _make_service(repo=repo)

    result = service.get_map(**_default_filter_kwargs())

    assert result.monitoring_areas == areas
    assert result.monitoring_zones == zones
    assert result.events == events


def test_get_map_forwards_every_filter_to_the_repository():
    repo = FakeMapRepository()
    service = _make_service(repo=repo)

    service.get_map(
        monitoring_area_id=3,
        risk_level="critical",
        alert_status="open",
        alert_only=True,
        detected_from=datetime(2026, 7, 29, 0, 0, 0),
        detected_to=datetime(2026, 7, 29, 23, 59, 0),
        limit=250,
    )

    assert repo.list_map_events_calls == [
        {
            "monitoring_area_id": 3,
            "risk_level": "critical",
            "alert_status": "open",
            "alert_only": True,
            "detected_from": datetime(2026, 7, 29, 0, 0, 0),
            "detected_to": datetime(2026, 7, 29, 23, 59, 0),
            "limit": 250,
        }
    ]


def test_get_map_passes_through_truncated_flag_true():
    repo = FakeMapRepository(truncated=True)
    service = _make_service(repo=repo)

    result = service.get_map(**_default_filter_kwargs())

    assert result.truncated is True


def test_get_map_passes_through_truncated_flag_false():
    repo = FakeMapRepository(truncated=False)
    service = _make_service(repo=repo)

    result = service.get_map(**_default_filter_kwargs())

    assert result.truncated is False


def test_get_map_passes_through_configuration_error_count():
    repo = FakeMapRepository(configuration_error_count=7)
    service = _make_service(repo=repo)

    result = service.get_map(**_default_filter_kwargs())

    assert result.configuration_error_count == 7


def test_get_map_empty_areas_zones_events():
    repo = FakeMapRepository(areas=[], zones=[], events=[])
    service = _make_service(repo=repo)

    result = service.get_map(**_default_filter_kwargs())

    assert result.monitoring_areas == []
    assert result.monitoring_zones == []
    assert result.events == []


def test_service_never_recalculates_final_score_or_risk_level():
    # The service must forward exactly what the repository returned --
    # it must never independently recompute final_score or risk_level.
    events = [_event(final_score=42, risk_level="watch")]
    repo = FakeMapRepository(events=events)
    service = _make_service(repo=repo)

    result = service.get_map(**_default_filter_kwargs())

    assert result.events[0].final_score == 42
    assert result.events[0].risk_level == "watch"
