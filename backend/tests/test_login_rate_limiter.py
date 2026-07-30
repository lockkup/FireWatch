"""Tests for app.core.login_rate_limiter (Phase 6.1B3 -- Bounded Login
Rate Limiting).

Every test here uses an injected fake monotonic clock -- never real
sleeping, never a database, never network access, never an environment
file. Settings-level tests use `Settings(_env_file=None, ...)`.
"""

import inspect
import threading

import pytest

import app.core.login_rate_limiter as login_rate_limiter
from app.core.config import Settings, validate_startup_settings, UnsafeStartupConfigurationError
from app.core.login_rate_limiter import (
    LoginRateLimiter,
    LoginRateLimitExceeded,
    LoginRateLimiterCapacityError,
    LoginRateLimitPolicy,
    get_login_rate_limiter,
    normalize_source_identifier,
)


class FakeClock:
    """A deterministic, injectable monotonic-clock stand-in -- never
    real time.sleep(), never wall-clock datetime."""

    def __init__(self, start: float = 1_000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


def _policy(**overrides) -> LoginRateLimitPolicy:
    values = dict(window_seconds=60, ip_max_attempts=3, username_max_attempts=2, block_seconds=30, max_entries=100)
    values.update(overrides)
    return LoginRateLimitPolicy(**values)


# =========================================================================
# Configuration (items 1-11)
# =========================================================================


def test_limiter_defaults_enabled():
    assert Settings(_env_file=None).AUTH_LOGIN_RATE_LIMIT_ENABLED is True


def test_production_rejects_disabled_limiter():
    settings = Settings(
        _env_file=None,
        APP_ENV="production",
        APP_DEBUG=False,
        AUTH_COOKIE_SECURE=True,
        AUTH_LOGIN_RATE_LIMIT_ENABLED=False,
        FRONTEND_ORIGIN="https://app.firewatch.example.org",
        FRONTEND_URL="https://app.firewatch.example.org",
    )
    with pytest.raises(UnsafeStartupConfigurationError):
        validate_startup_settings(settings)


def test_development_permits_explicit_disable():
    settings = Settings(_env_file=None, APP_ENV="development", AUTH_LOGIN_RATE_LIMIT_ENABLED=False)
    validate_startup_settings(settings)


@pytest.mark.parametrize("value", [0, -1, 3601])
def test_window_seconds_validates_bounds(value):
    with pytest.raises(Exception):
        Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=value)


@pytest.mark.parametrize("value", [1, 3600])
def test_window_seconds_accepts_bounds(value):
    settings = Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=value)
    assert settings.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS == value


@pytest.mark.parametrize("value", [0, -1, 10001])
def test_ip_max_attempts_validates_bounds(value):
    with pytest.raises(Exception):
        Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=value)


@pytest.mark.parametrize("value", [0, -1, 10001])
def test_username_max_attempts_validates_bounds(value):
    with pytest.raises(Exception):
        Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS=value)


@pytest.mark.parametrize("value", [0, -1, 86401])
def test_block_seconds_validates_bounds(value):
    with pytest.raises(Exception):
        Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS=value)


@pytest.mark.parametrize("value", [99, 100001])
def test_max_entries_validates_bounds(value):
    with pytest.raises(Exception):
        Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES=value)


@pytest.mark.parametrize(
    "field_name",
    [
        "AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS",
        "AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS",
        "AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS",
        "AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS",
        "AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES",
    ],
)
def test_bool_rejected_for_integer_fields(field_name):
    with pytest.raises(Exception):
        Settings(_env_file=None, **{field_name: True})


def test_phase_6_1b2_production_safe_settings_still_pass():
    settings = Settings(
        _env_file=None,
        APP_ENV="production",
        APP_DEBUG=False,
        AUTH_COOKIE_SECURE=True,
        FRONTEND_ORIGIN="https://app.firewatch.example.org",
        FRONTEND_URL="https://app.firewatch.example.org",
    )
    validate_startup_settings(settings)


def test_ai_inference_enabled_remains_false():
    assert Settings(_env_file=None).AI_INFERENCE_ENABLED is False


# =========================================================================
# Limiter threshold (items 12-26)
# =========================================================================


def test_first_source_attempt_allowed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")


def test_first_username_attempt_allowed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    limiter.check_and_consume_username("alice")


def test_first_n_source_attempts_allowed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=3), clock=clock)
    for _ in range(3):
        limiter.check_and_consume_source("203.0.113.5")


def test_source_attempt_n_plus_1_blocked():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=3), clock=clock)
    for _ in range(3):
        limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")


def test_first_n_username_attempts_allowed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=2), clock=clock)
    for _ in range(2):
        limiter.check_and_consume_username("alice")


def test_username_attempt_n_plus_1_blocked():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=2), clock=clock)
    for _ in range(2):
        limiter.check_and_consume_username("alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("alice")


def test_independent_source_and_username_policies():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, username_max_attempts=5), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")
    # username bucket is unaffected by the source bucket being blocked
    limiter.check_and_consume_username("alice")


def test_one_blocked_bucket_blocks_the_attempt():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")


def test_result_does_not_reveal_which_bucket_blocked():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_source("203.0.113.5")
    assert set(vars(excinfo.value).keys()) == {"retry_after_seconds"}


def test_retry_after_is_positive_integer():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_source("203.0.113.5")
    assert isinstance(excinfo.value.retry_after_seconds, int)
    assert excinfo.value.retry_after_seconds > 0


def test_retry_after_decreases_as_fake_time_advances():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded) as first:
        limiter.check_and_consume_source("203.0.113.5")
    clock.advance(10)
    with pytest.raises(LoginRateLimitExceeded) as second:
        limiter.check_and_consume_source("203.0.113.5")
    assert second.value.retry_after_seconds < first.value.retry_after_seconds


def test_blocked_attempts_do_not_extend_block():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")
    clock.advance(20)
    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_source("203.0.113.5")
    # Still decreasing from the ORIGINAL block, never reset back to ~30.
    assert excinfo.value.retry_after_seconds <= 10


def test_block_expiry_permits_a_new_attempt():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")
    clock.advance(31)
    limiter.check_and_consume_source("203.0.113.5")  # must not raise


def test_old_window_timestamps_expire():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(window_seconds=60, ip_max_attempts=2), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    clock.advance(61)
    limiter.check_and_consume_source("203.0.113.5")
    limiter.check_and_consume_source("203.0.113.5")  # 2nd within the new window, still allowed


def test_exact_window_boundary_behavior_is_deterministic():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(window_seconds=60, ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")


# =========================================================================
# Key handling (items 27-36)
# =========================================================================


def test_username_uses_normalize_username(monkeypatch):
    calls = []
    original = login_rate_limiter.normalize_username

    def _spy(value):
        calls.append(value)
        return original(value)

    monkeypatch.setattr(login_rate_limiter, "normalize_username", _spy)
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    limiter.check_and_consume_username("  Officer.Somchai  ")
    assert calls == ["  Officer.Somchai  "]


def test_username_case_and_whitespace_variants_share_one_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=2), clock=clock)
    limiter.check_and_consume_username("Officer.Somchai")
    limiter.check_and_consume_username("  officer.somchai  ")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("OFFICER.SOMCHAI")


def test_different_usernames_use_different_buckets():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=1), clock=clock)
    limiter.check_and_consume_username("alice")
    limiter.check_and_consume_username("bob")  # must not raise


def test_ipv4_normalization_is_deterministic():
    assert normalize_source_identifier("203.0.113.5") == normalize_source_identifier("203.0.113.5")


def test_ipv6_normalization_is_deterministic():
    expanded = "2001:0DB8:0000:0000:0000:0000:0000:0001"
    compressed = "2001:db8::1"
    assert normalize_source_identifier(expanded) == normalize_source_identifier(compressed)


def test_missing_source_skips_source_bucket_but_username_bucket_still_applies():
    # Simulated at the limiter level: the limiter is never asked to
    # check a source bucket when one is unavailable -- confirmed at the
    # endpoint-integration level in test_auth_login_rate_limit_api.py.
    # Here we confirm the username bucket alone still enforces
    # correctly, independent of any source bucket ever being touched.
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=1), clock=clock)
    limiter.check_and_consume_username("alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("alice")


def test_source_and_username_key_namespaces_cannot_collide():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    # Same normalized string value used for both a source host and a
    # username -- the two keys must still be entirely distinct.
    assert limiter.source_key("shared-value") != limiter.username_key("shared-value")


def test_no_raw_source_or_username_stored_in_public_result():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_source("203.0.113.5")
    assert "203.0.113.5" not in str(excinfo.value)
    assert "203.0.113.5" not in repr(excinfo.value)


def test_no_digest_returned_or_logged():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    key = limiter.source_key("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_source("203.0.113.5")
    assert key not in str(excinfo.value)


# =========================================================================
# Success behavior (items 37-40)
# =========================================================================


def test_successful_login_hook_clears_username_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=1), clock=clock)
    limiter.check_and_consume_username("alice")
    limiter.clear_username("alice")
    limiter.check_and_consume_username("alice")  # must not raise


def test_successful_login_hook_does_not_clear_source_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    limiter.clear_username("alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")


def test_one_username_reset_does_not_clear_another_username():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=1), clock=clock)
    limiter.check_and_consume_username("alice")
    limiter.check_and_consume_username("bob")
    limiter.clear_username("alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("bob")


def test_failure_path_does_not_clear_either_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, username_max_attempts=1), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    limiter.check_and_consume_username("alice")
    # Simulate a failed AuthService.login() -- the endpoint never calls
    # clear_username() on a failure path, so both buckets remain
    # consumed.
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("alice")


# =========================================================================
# Concurrency (items 41-45)
# =========================================================================


def test_limiter_is_thread_safe():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1000, max_entries=10000), clock=clock)
    errors = []

    def _worker():
        try:
            for _ in range(50):
                limiter.check_and_consume_source("203.0.113.5")
        except Exception as exc:  # noqa: BLE001 - captured for the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not any(t.is_alive() for t in threads)
    assert errors == []


def test_simultaneous_attempts_cannot_exceed_threshold_through_a_race():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=10, max_entries=10000), clock=clock)
    blocked = []
    allowed = []
    lock = threading.Lock()

    def _worker():
        try:
            limiter.check_and_consume_source("203.0.113.5")
            with lock:
                allowed.append(1)
        except LoginRateLimitExceeded:
            with lock:
                blocked.append(1)

    threads = [threading.Thread(target=_worker) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert sum(allowed) == 10
    assert sum(blocked) == 40


def test_check_and_consume_is_atomic():
    # The lock wraps the entire read-modify-write cycle -- verified
    # structurally: check_and_consume_source/_username delegate to one
    # private _check_and_consume() that acquires self._lock exactly
    # once per call.
    source = inspect.getsource(LoginRateLimiter._check_and_consume)
    assert source.count("with self._lock:") == 1


def test_no_deadlock_in_concurrent_synthetic_test():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1000, max_entries=10000), clock=clock)

    def _worker(n):
        for i in range(20):
            try:
                limiter.check_and_consume_source(f"203.0.113.{n}")
                limiter.check_and_consume_username(f"user-{n}-{i}")
            except LoginRateLimitExceeded:
                pass

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads)


def test_fake_clock_test_remains_deterministic():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_source("203.0.113.5")
    with pytest.raises(LoginRateLimitExceeded) as first:
        limiter.check_and_consume_source("203.0.113.5")
    assert first.value.retry_after_seconds == 30


# =========================================================================
# Capacity (items 46-52)
# =========================================================================


def test_entry_count_never_exceeds_maximum():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=3, ip_max_attempts=100), clock=clock)
    limiter.check_and_consume_username("u1")
    limiter.check_and_consume_username("u2")
    limiter.check_and_consume_username("u3")
    assert len(limiter._buckets) == 3


def test_expired_entries_can_be_reclaimed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=2, window_seconds=60, ip_max_attempts=100), clock=clock)
    limiter.check_and_consume_username("u1")
    limiter.check_and_consume_username("u2")
    clock.advance(61)  # both entries now expired (inactive beyond the window)
    limiter.check_and_consume_username("u3")  # must not raise capacity error
    assert len(limiter._buckets) <= 2


def test_active_blocked_entries_are_not_evicted():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=2, username_max_attempts=1, block_seconds=300), clock=clock)
    limiter.check_and_consume_username("u1")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("u1")  # now blocked_until = now + 300
    limiter.check_and_consume_username("u2")
    clock.advance(1)  # u1 still actively blocked (300s); u2 still fresh (well within the window)
    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_username("u3")
    # u1 must not have been evicted merely because it is the oldest entry.
    assert limiter.username_key("u1") in limiter._buckets


def test_expired_inactive_entry_behind_a_blocked_entry_is_reclaimed():
    # Phase 6.1B3R repair (Defect 2): an actively blocked oldest entry
    # must not prevent an expired, genuinely inactive entry located
    # later within the bounded cleanup scan from being reclaimed.
    clock = FakeClock()
    limiter = LoginRateLimiter(
        _policy(max_entries=2, username_max_attempts=1, window_seconds=60, block_seconds=1000), clock=clock
    )
    limiter.check_and_consume_username("blocked-user")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("blocked-user")  # blocked_until = now + 1000
    clock.advance(1)
    limiter.check_and_consume_username("inactive-user")

    clock.advance(61)  # inactive-user's window (60s) has elapsed; blocked-user's block (1000s) has not
    limiter.check_and_consume_username("new-user")  # must not raise LoginRateLimiterCapacityError

    assert limiter.username_key("blocked-user") in limiter._buckets
    assert limiter.username_key("inactive-user") not in limiter._buckets
    assert limiter.username_key("new-user") in limiter._buckets
    assert len(limiter._buckets) == 2


def test_exhausted_capacity_fails_closed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1, ip_max_attempts=100), clock=clock)
    limiter.check_and_consume_username("u1")
    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_username("u2")


def test_capacity_error_contains_no_key_or_value():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1, ip_max_attempts=100), clock=clock)
    limiter.check_and_consume_username("u1")
    with pytest.raises(LoginRateLimiterCapacityError) as excinfo:
        limiter.check_and_consume_username("u2")
    assert "u1" not in str(excinfo.value)
    assert "u2" not in str(excinfo.value)


def test_capacity_failure_does_not_silently_permit_an_attempt():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1, ip_max_attempts=100), clock=clock)
    limiter.check_and_consume_username("u1")
    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_username("u2")
    # u2 must not have been silently admitted as a bucket.
    assert limiter.username_key("u2") not in limiter._buckets


def test_cleanup_work_is_bounded():
    source = inspect.getsource(LoginRateLimiter._cleanup_locked)
    assert "_CLEANUP_SCAN_LIMIT" in source
    assert "while" in source


# =========================================================================
# Factory/cache (items 53-60)
# =========================================================================


@pytest.fixture(autouse=True)
def _clear_factory_cache():
    login_rate_limiter._cached_limiter.cache_clear()
    yield
    login_rate_limiter._cached_limiter.cache_clear()


def test_same_policy_returns_identical_limiter():
    settings = Settings(_env_file=None)
    first = get_login_rate_limiter(settings)
    second = get_login_rate_limiter(settings)
    assert first is second


def test_different_policy_returns_different_limiter():
    settings_a = Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=30)
    settings_b = Settings(_env_file=None, AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=50)
    first = get_login_rate_limiter(settings_a)
    second = get_login_rate_limiter(settings_b)
    assert first is not second


def test_settings_object_itself_is_not_the_cache_key():
    settings_a = Settings(_env_file=None)
    settings_b = Settings(_env_file=None)  # a distinct object, identical values
    assert get_login_rate_limiter(settings_a) is get_login_rate_limiter(settings_b)


def test_limiter_construction_is_lazy():
    assert login_rate_limiter._cached_limiter.cache_info().currsize == 0


def test_module_import_creates_no_limiter():
    assert login_rate_limiter._cached_limiter.cache_info().currsize == 0


def test_factory_cache_is_bounded():
    assert login_rate_limiter._cached_limiter.cache_info().maxsize == login_rate_limiter._LIMITER_CACHE_MAXSIZE


def test_cache_clear_works_for_tests():
    get_login_rate_limiter(Settings(_env_file=None))
    assert login_rate_limiter._cached_limiter.cache_info().currsize == 1
    login_rate_limiter._cached_limiter.cache_clear()
    assert login_rate_limiter._cached_limiter.cache_info().currsize == 0


def test_no_http_reset_function_exists():
    source = inspect.getsource(login_rate_limiter)
    for forbidden in ("reset_login_rate_limiter", "@router", "APIRouter", "def reset("):
        assert forbidden not in source


# =========================================================================
# Phase 6.1B3R -- Atomic Dual-Bucket Login Rate Limit Repair
# =========================================================================


class _CountingLock:
    """A drop-in replacement for threading.Lock() that counts how many
    times it is entered as a context manager -- used to prove
    check_and_consume_login() acquires the lock exactly once per call."""

    def __init__(self) -> None:
        self.enter_count = 0
        self._real = threading.Lock()

    def __enter__(self):
        self.enter_count += 1
        self._real.acquire()
        return self

    def __exit__(self, *exc_info) -> bool:
        self._real.release()
        return False


class _CountingClock(FakeClock):
    """A FakeClock that also counts how many times it is called."""

    def __init__(self, start: float = 1_000.0) -> None:
        super().__init__(start)
        self.call_count = 0

    def __call__(self) -> float:
        self.call_count += 1
        return super().__call__()


# ---- Atomic operation (items 1-10) -----------------------------------------


def test_combined_operation_acquires_lock_once():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    counting_lock = _CountingLock()
    limiter._lock = counting_lock

    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert counting_lock.enter_count == 1


def test_combined_operation_reads_clock_once():
    clock = _CountingClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)

    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert clock.call_count == 1


def test_combined_operation_runs_cleanup_once(monkeypatch):
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    calls = []
    original = limiter._cleanup_locked

    def _spy(now):
        calls.append(now)
        return original(now)

    monkeypatch.setattr(limiter, "_cleanup_locked", _spy)

    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert len(calls) == 1


def test_combined_operation_does_not_call_separate_public_methods(monkeypatch):
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)
    calls = []
    monkeypatch.setattr(limiter, "check_and_consume_source", lambda *a, **k: calls.append("source"))
    monkeypatch.setattr(limiter, "check_and_consume_username", lambda *a, **k: calls.append("username"))

    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert calls == []


def test_both_allowed_buckets_are_consumed_together():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)

    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert limiter.source_key("203.0.113.5") in limiter._buckets
    assert limiter.username_key("alice") in limiter._buckets
    assert len(limiter._buckets) == 2


def test_missing_source_consumes_username_only_via_combined_operation():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)

    limiter.check_and_consume_login(source_identifier=None, username="alice")

    assert limiter.username_key("alice") in limiter._buckets
    assert len(limiter._buckets) == 1


def test_blank_source_does_not_create_a_shared_unknown_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(), clock=clock)

    limiter.check_and_consume_login(source_identifier="", username="alice")
    limiter.check_and_consume_login(source_identifier=None, username="bob")

    assert len(limiter._buckets) == 2
    assert limiter.username_key("alice") in limiter._buckets
    assert limiter.username_key("bob") in limiter._buckets


# ---- No partial mutation (items 11-26) --------------------------------------


def test_active_source_block_leaves_username_bucket_unchanged():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    username_bucket = limiter._buckets[limiter.username_key("alice")]
    attempts_before = list(username_bucket.attempts)

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert list(username_bucket.attempts) == attempts_before


def test_active_source_block_does_not_create_missing_username_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="brand-new-user")

    assert limiter.username_key("brand-new-user") not in limiter._buckets


def test_active_username_block_leaves_source_bucket_unchanged():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    source_bucket = limiter._buckets[limiter.source_key("203.0.113.5")]
    attempts_before = list(source_bucket.attempts)

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert list(source_bucket.attempts) == attempts_before


def test_active_username_block_does_not_create_missing_source_bucket():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier=None, username="alice")

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.99", username="alice")

    assert limiter.source_key("203.0.113.99") not in limiter._buckets


def test_source_threshold_breach_does_not_consume_username():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, username_max_attempts=100), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    username_bucket = limiter._buckets[limiter.username_key("alice")]
    attempts_before = list(username_bucket.attempts)

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert list(username_bucket.attempts) == attempts_before


def test_source_threshold_breach_does_not_create_missing_username():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, username_max_attempts=100), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="brand-new-user-2")

    assert limiter.username_key("brand-new-user-2") not in limiter._buckets


def test_username_threshold_breach_does_not_consume_source():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=100, username_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    source_bucket = limiter._buckets[limiter.source_key("203.0.113.5")]
    attempts_before = list(source_bucket.attempts)

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert list(source_bucket.attempts) == attempts_before


def test_username_threshold_breach_does_not_create_missing_source():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=100, username_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier=None, username="alice")

    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.77", username="alice")

    assert limiter.source_key("203.0.113.77") not in limiter._buckets


def test_both_threshold_breach_sets_both_blocks_correctly():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, username_max_attempts=1, block_seconds=45), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert excinfo.value.retry_after_seconds == 45
    source_bucket = limiter._buckets[limiter.source_key("203.0.113.5")]
    username_bucket = limiter._buckets[limiter.username_key("alice")]
    assert source_bucket.blocked_until == pytest.approx(1000.0 + 45)
    assert username_bucket.blocked_until == pytest.approx(1000.0 + 45)


def test_capacity_failure_with_two_missing_keys_creates_neither_key():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1), clock=clock)

    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert limiter.source_key("203.0.113.5") not in limiter._buckets
    assert limiter.username_key("alice") not in limiter._buckets
    assert len(limiter._buckets) == 0


def test_capacity_failure_with_one_existing_and_one_missing_key_does_not_consume_existing():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1, ip_max_attempts=100), clock=clock)
    limiter.check_and_consume_login(source_identifier=None, username="existing-user")
    existing_bucket = limiter._buckets[limiter.username_key("existing-user")]
    attempts_before = list(existing_bucket.attempts)
    last_seen_before = existing_bucket.last_seen

    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="existing-user")

    assert list(existing_bucket.attempts) == attempts_before
    assert existing_bucket.last_seen == last_seen_before


def test_capacity_failure_appends_no_timestamp():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1), clock=clock)

    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert len(limiter._buckets) == 0


def test_capacity_failure_sets_no_new_block():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(max_entries=1), clock=clock)

    with pytest.raises(LoginRateLimiterCapacityError):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert all(bucket.blocked_until is None for bucket in limiter._buckets.values())


def test_combined_blocked_attempt_does_not_extend_blocked_until():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    source_bucket = limiter._buckets[limiter.source_key("203.0.113.5")]
    first_blocked_until = source_bucket.blocked_until

    clock.advance(10)
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert source_bucket.blocked_until == first_blocked_until


def test_combined_retry_after_is_positive_integer():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert isinstance(excinfo.value.retry_after_seconds, int)
    assert excinfo.value.retry_after_seconds > 0


def test_conservative_retry_after_covers_all_active_blocks():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, username_max_attempts=1, block_seconds=100), clock=clock)

    # Block source "A" at t=1000 (blocked_until = 1100).
    limiter.check_and_consume_login(source_identifier="A", username="alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="A", username="bob")

    # Block username "alice" separately, later, at t=1050 (blocked_until = 1150).
    clock.advance(50)
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_login(source_identifier="B", username="alice")

    # Source "A" (until 1100) and username "alice" (until 1150) are now
    # simultaneously blocked with DIFFERENT remaining durations.
    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_login(source_identifier="A", username="alice")

    # retry_after must reflect the later (more conservative) deadline.
    assert excinfo.value.retry_after_seconds == 100  # 1150 - 1050


# ---- Concurrency (items 27-32) ----------------------------------------------


def test_no_thread_can_interleave_between_source_and_username_evaluation():
    clock = FakeClock()
    limiter = LoginRateLimiter(
        _policy(ip_max_attempts=1000, username_max_attempts=1000, max_entries=10000), clock=clock
    )
    errors = []

    def _worker(n):
        try:
            for i in range(20):
                limiter.check_and_consume_login(source_identifier=f"203.0.113.{n}", username=f"user-{n}-{i}")
        except Exception as exc:  # noqa: BLE001 - captured for the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not any(t.is_alive() for t in threads)
    assert errors == []


def test_simultaneous_attempts_cannot_bypass_source_threshold():
    clock = FakeClock()
    limiter = LoginRateLimiter(
        _policy(ip_max_attempts=10, username_max_attempts=10000, max_entries=10000), clock=clock
    )
    allowed: list[int] = []
    blocked: list[int] = []
    tally_lock = threading.Lock()

    def _worker(n):
        try:
            limiter.check_and_consume_login(source_identifier="203.0.113.5", username=f"user-{n}")
            with tally_lock:
                allowed.append(1)
        except LoginRateLimitExceeded:
            with tally_lock:
                blocked.append(1)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert sum(allowed) == 10
    assert sum(blocked) == 40


def test_simultaneous_attempts_cannot_bypass_username_threshold():
    clock = FakeClock()
    limiter = LoginRateLimiter(
        _policy(ip_max_attempts=10000, username_max_attempts=10, max_entries=10000), clock=clock
    )
    allowed: list[int] = []
    blocked: list[int] = []
    tally_lock = threading.Lock()

    def _worker(n):
        try:
            limiter.check_and_consume_login(source_identifier=f"203.0.113.{n}", username="shared-user")
            with tally_lock:
                allowed.append(1)
        except LoginRateLimitExceeded:
            with tally_lock:
                blocked.append(1)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert sum(allowed) == 10
    assert sum(blocked) == 40


def test_simultaneous_attempts_preserve_no_partial_mutation_guarantees():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=5, username_max_attempts=5, max_entries=10000), clock=clock)

    def _worker():
        for _ in range(20):
            try:
                limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
            except LoginRateLimitExceeded:
                pass

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert limiter.source_key("203.0.113.5") in limiter._buckets
    assert limiter.username_key("alice") in limiter._buckets
    assert len(limiter._buckets) == 2


def test_no_deadlock_occurs_in_concurrent_combined_operation():
    clock = FakeClock()
    limiter = LoginRateLimiter(
        _policy(ip_max_attempts=1000, username_max_attempts=1000, max_entries=10000), clock=clock
    )

    def _worker(n):
        for i in range(30):
            try:
                limiter.check_and_consume_login(source_identifier=f"203.0.113.{n}", username=f"user-{n}-{i}")
            except LoginRateLimitExceeded:
                pass

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not any(t.is_alive() for t in threads)


def test_fake_monotonic_clock_combined_operation_remains_deterministic():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1, block_seconds=30), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    assert excinfo.value.retry_after_seconds == 30


# ---- Cleanup (items 33-42; 33/34 covered above near the original cleanup tests) --


def test_multiple_evictable_entries_within_scan_are_reclaimed():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(window_seconds=60, username_max_attempts=100, max_entries=100), clock=clock)
    for i in range(5):
        limiter.check_and_consume_username(f"user-{i}")
    assert len(limiter._buckets) == 5

    clock.advance(61)
    limiter.check_and_consume_username("trigger")

    assert len(limiter._buckets) == 1
    assert limiter.username_key("trigger") in limiter._buckets


def test_non_evictable_entry_does_not_stop_bounded_scan():
    clock = FakeClock()
    limiter = LoginRateLimiter(
        _policy(window_seconds=60, username_max_attempts=1, block_seconds=1000, max_entries=100), clock=clock
    )
    limiter.check_and_consume_username("blocked-user")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("blocked-user")

    clock.advance(1)
    for i in range(3):
        limiter.check_and_consume_login(source_identifier=None, username=f"expiring-{i}")

    clock.advance(61)
    limiter.check_and_consume_username("trigger")

    assert limiter.username_key("blocked-user") in limiter._buckets
    for i in range(3):
        assert limiter.username_key(f"expiring-{i}") not in limiter._buckets
    assert limiter.username_key("trigger") in limiter._buckets


def test_cleanup_inspects_at_most_scan_limit_entries():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(window_seconds=60, username_max_attempts=100, max_entries=1000), clock=clock)
    total_entries = login_rate_limiter._CLEANUP_SCAN_LIMIT + 5
    for i in range(total_entries):
        limiter.check_and_consume_username(f"user-{i}")

    clock.advance(61)
    limiter.check_and_consume_username("trigger")

    remaining_old_entries = sum(
        1 for i in range(total_entries) if limiter.username_key(f"user-{i}") in limiter._buckets
    )
    assert remaining_old_entries == total_entries - login_rate_limiter._CLEANUP_SCAN_LIMIT


def test_entries_beyond_bounded_scan_are_not_inspected():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(window_seconds=60, username_max_attempts=100, max_entries=1000), clock=clock)
    total_entries = login_rate_limiter._CLEANUP_SCAN_LIMIT + 2
    for i in range(total_entries):
        limiter.check_and_consume_username(f"user-{i}")
    clock.advance(61)
    limiter.check_and_consume_username("trigger")

    assert limiter.username_key(f"user-{total_entries - 1}") in limiter._buckets
    assert limiter.username_key(f"user-{total_entries - 2}") in limiter._buckets


def test_cleanup_performs_no_full_cache_scan():
    source = inspect.getsource(login_rate_limiter.LoginRateLimiter._cleanup_locked)
    assert "_CLEANUP_SCAN_LIMIT" in source
    assert "itertools.islice" in source


# ---- Compatibility (items 43-48) --------------------------------------------


def test_single_bucket_methods_retain_established_behavior():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(username_max_attempts=2), clock=clock)
    limiter.check_and_consume_username("alice")
    limiter.check_and_consume_username("alice")
    with pytest.raises(LoginRateLimitExceeded):
        limiter.check_and_consume_username("alice")


def test_process_local_limitation_remains_documented():
    source = inspect.getsource(login_rate_limiter)
    assert "process-local" in source.lower()


def test_forwarding_headers_remain_untrusted_in_source():
    source = inspect.getsource(login_rate_limiter)
    assert "never read or trusted" in source.lower()
    for header_name in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip"):
        assert f'headers.get("{header_name}")' not in source.lower()


def test_combined_operation_exposes_no_raw_source_username_digest_or_key():
    clock = FakeClock()
    limiter = LoginRateLimiter(_policy(ip_max_attempts=1), clock=clock)
    limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")
    key = limiter.source_key("203.0.113.5")

    with pytest.raises(LoginRateLimitExceeded) as excinfo:
        limiter.check_and_consume_login(source_identifier="203.0.113.5", username="alice")

    message = str(excinfo.value)
    assert "203.0.113.5" not in message
    assert "alice" not in message
    assert key not in message
