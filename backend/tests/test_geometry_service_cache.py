from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.services.geometry_service import (
    PreparedGeometryCache,
    get_prepared_geometry_cache,
)

# ---- PreparedGeometryCache tests only. No real geometry construction
# is required to exercise cache behavior -- a cheap sentinel factory
# stands in for prep(shape(...)).


def _counting_factory(counter: list):
    def factory():
        counter.append(1)
        return object()

    return factory


def test_cache_hit_for_same_monitoring_area_id_and_boundary_version():
    cache = PreparedGeometryCache()
    calls: list = []

    first = cache.get_or_create(1, "version-a", _counting_factory(calls))
    second = cache.get_or_create(1, "version-a", _counting_factory(calls))

    assert first is second
    assert len(calls) == 1


def test_boundary_version_change_invalidates_old_result():
    cache = PreparedGeometryCache()
    calls: list = []

    first = cache.get_or_create(1, "version-a", _counting_factory(calls))
    second = cache.get_or_create(1, "version-b", _counting_factory(calls))

    assert first is not second
    assert len(calls) == 2
    assert len(cache) == 2  # both versions remain cached under distinct keys


def test_never_caches_by_monitoring_area_id_alone():
    cache = PreparedGeometryCache()
    calls: list = []

    cache.get_or_create(1, "version-a", _counting_factory(calls))
    cache.get_or_create(1, "version-b", _counting_factory(calls))

    # Same monitoring_area_id, different boundary_version -- must be two
    # distinct entries, not one keyed only by monitoring_area_id.
    assert len(cache) == 2


def test_bounded_eviction_drops_least_recently_used():
    cache = PreparedGeometryCache(max_size=2)
    calls: list = []

    cache.get_or_create(1, "v1", _counting_factory(calls))
    cache.get_or_create(2, "v1", _counting_factory(calls))
    cache.get_or_create(3, "v1", _counting_factory(calls))  # evicts (1, "v1")

    assert len(cache) == 2

    # (1, "v1") was evicted -- fetching it again must rebuild, not reuse.
    calls_before = len(calls)
    cache.get_or_create(1, "v1", _counting_factory(calls))
    assert len(calls) == calls_before + 1


def test_recently_used_entry_survives_eviction():
    cache = PreparedGeometryCache(max_size=2)
    calls: list = []

    first = cache.get_or_create(1, "v1", _counting_factory(calls))
    cache.get_or_create(2, "v1", _counting_factory(calls))
    cache.get_or_create(1, "v1", _counting_factory(calls))  # touch (1, "v1") again
    cache.get_or_create(3, "v1", _counting_factory(calls))  # should evict (2, "v1"), not (1, "v1")

    calls_before = len(calls)
    again = cache.get_or_create(1, "v1", _counting_factory(calls))
    assert again is first
    assert len(calls) == calls_before  # no rebuild -- (1, "v1") was still cached


def test_max_size_of_128_by_default():
    cache = PreparedGeometryCache()
    calls: list = []
    for i in range(200):
        cache.get_or_create(i, "v1", _counting_factory(calls))

    assert len(cache) == 128


def test_invalidate_removes_only_the_given_monitoring_area_id():
    cache = PreparedGeometryCache()
    calls: list = []
    cache.get_or_create(1, "v1", _counting_factory(calls))
    cache.get_or_create(2, "v1", _counting_factory(calls))

    cache.invalidate(1)

    assert len(cache) == 1
    calls_before = len(calls)
    cache.get_or_create(1, "v1", _counting_factory(calls))
    assert len(calls) == calls_before + 1  # rebuilt -- no stale entry returned


def test_invalidate_drops_every_boundary_version_for_that_area():
    cache = PreparedGeometryCache()
    calls: list = []
    cache.get_or_create(1, "v1", _counting_factory(calls))
    cache.get_or_create(1, "v2", _counting_factory(calls))

    cache.invalidate(1)

    assert len(cache) == 0


def test_clear_empties_the_entire_cache():
    cache = PreparedGeometryCache()
    calls: list = []
    cache.get_or_create(1, "v1", _counting_factory(calls))
    cache.get_or_create(2, "v1", _counting_factory(calls))

    cache.clear()

    assert len(cache) == 0


def test_get_prepared_geometry_cache_returns_a_shared_bounded_instance():
    get_prepared_geometry_cache.cache_clear()
    try:
        first = get_prepared_geometry_cache()
        second = get_prepared_geometry_cache()
        assert first is second
        assert isinstance(first, PreparedGeometryCache)
    finally:
        get_prepared_geometry_cache.cache_clear()


def test_cache_can_be_cleared_between_tests_via_dependency_injection():
    # Tests are expected to construct their own PreparedGeometryCache()
    # instance (dependency injection) rather than rely on any shared
    # global state -- verifies two independently constructed caches
    # never interfere with each other.
    cache_one = PreparedGeometryCache()
    cache_two = PreparedGeometryCache()
    calls: list = []

    cache_one.get_or_create(1, "v1", _counting_factory(calls))

    assert len(cache_one) == 1
    assert len(cache_two) == 0


def test_normal_concurrent_reads_after_warmup_return_the_identical_object():
    # The realistic FastAPI/threaded scenario: many concurrent requests
    # hitting an already-populated cache. Once a key is warm, concurrent
    # get_or_create() calls for it must all be pure hits returning the
    # same object -- never rebuild, never a torn/corrupted read.
    cache = PreparedGeometryCache(max_size=16)
    calls: list = []
    for key_index in range(8):
        cache.get_or_create(key_index, "v1", _counting_factory(calls))
    calls_after_warmup = len(calls)

    def worker(i: int):
        return cache.get_or_create(i % 8, "v1", _counting_factory(calls))

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(worker, range(400)))

    assert len(results) == 400
    assert len(calls) == calls_after_warmup  # every concurrent call was a hit, nothing rebuilt
    for key_index in range(8):
        matching = [r for i, r in enumerate(results) if i % 8 == key_index]
        assert len(set(id(m) for m in matching)) == 1


def test_concurrent_first_access_across_many_keys_stays_bounded_and_consistent():
    # Concurrent *misses* (first access) across more keys than max_size
    # may each build their own object before the lock briefly serializes
    # storage -- that's wasted work, not corruption. What must hold is:
    # the cache never exceeds its bound, never raises, and every key
    # ends up retrievable afterward with a stable object on the next hit.
    cache = PreparedGeometryCache(max_size=16)
    calls: list = []

    def worker(i: int):
        return cache.get_or_create(i, "v1", _counting_factory(calls))

    with ThreadPoolExecutor(max_workers=16) as executor:
        results = list(executor.map(worker, range(100)))

    assert len(results) == 100
    assert len(cache) <= 16

    # Whatever the concurrent phase left behind, the cache's internal
    # state is consistent afterward: a call for any key either misses
    # once (rebuilding) or hits -- and a second call for that same key,
    # made once no further concurrent activity is in flight, is always
    # a guaranteed hit with no further rebuild.
    cache.get_or_create(99, "v1", _counting_factory(calls))
    calls_after_first = len(calls)
    cache.get_or_create(99, "v1", _counting_factory(calls))
    assert len(calls) == calls_after_first


def test_no_strtree_usage_in_geometry_service():
    # Checks for actual code usage (import or instantiation) -- not the
    # module docstring's explanation of why STRtree is deliberately not
    # used yet, which legitimately contains the word.
    source = (
        Path(__file__).resolve().parent.parent / "app" / "services" / "geometry_service.py"
    ).read_text(encoding="utf-8")
    assert "import STRtree" not in source
    assert "shapely.strtree" not in source
    assert "STRtree(" not in source
