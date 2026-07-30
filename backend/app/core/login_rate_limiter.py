"""Bounded, thread-safe, process-local login rate limiter (Phase 6.1B3
-- Bounded Login Rate Limiting).

An application-level defense layer only, aimed at reducing credential
stuffing, password-spraying, rapid brute-force attempts, and excessive
Argon2/database work against POST /api/auth/login. This module makes no
claim of cross-process, cross-server, reverse-proxy, CDN, or distributed
rate-limit coordination -- every LoginRateLimiter instance holds state
only in this one process's memory, and a deployment running multiple
backend processes has one independent limiter per process. Trusted
client-IP handling (X-Forwarded-For, Forwarded, X-Real-IP,
CF-Connecting-IP, True-Client-IP, or any other forwarding header) is
deliberately never read or trusted anywhere in this module -- only
Request.client.host, which is itself only as trustworthy as the ASGI
server's own transport-level connection info. Proxy trust remains an
ASGI-server/deployment configuration responsibility, not application
code.

Uses only Python standard-library components (collections, dataclasses,
functools, hashlib, ipaddress, math, threading, time) -- no third-party
rate-limit package, no Redis, no database table, no shared/distributed
backend of any kind.
"""

import hashlib
import ipaddress
import math
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

from app.core.config import Settings, get_settings
from app.core.security import normalize_username

_SOURCE_BUCKET_PREFIX = "source"
_USERNAME_BUCKET_PREFIX = "username"

# A single opportunistic-cleanup pass never inspects more than this many
# of the least-recently-touched entries -- bounded work per call, never
# an unbounded full-cache scan (Phase 6.1B3 section I).
_CLEANUP_SCAN_LIMIT = 8

# A non-IP source host (or a test double's synthetic hostname) is bounded
# to this length before being used as a rate-limit key -- matches the
# maximum length of a DNS hostname.
_MAX_HOST_IDENTIFIER_LENGTH = 253

_LIMITER_CACHE_MAXSIZE = 8


class LoginRateLimiterCapacityError(RuntimeError):
    """Raised when the limiter's bounded storage is full and cannot
    safely admit a new key even after opportunistic cleanup. Never
    includes a key, IP, username, or count -- the caller (the login
    endpoint) must fail closed and never call AuthService.login() when
    this is raised."""


class LoginRateLimitExceeded(Exception):
    """Raised when a check-and-consume operation is blocked. Carries
    only a positive integer retry_after_seconds -- never a raw key, IP,
    username, internal digest, attempt count, or which bucket (source
    vs. username) triggered the block."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("login rate limit exceeded")
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class LoginRateLimitPolicy:
    """Immutable, independently testable rate-limit policy -- every
    field is a plain primitive so it can also serve as a process-local
    cache key (see get_login_rate_limiter() below)."""

    window_seconds: int
    ip_max_attempts: int
    username_max_attempts: int
    block_seconds: int
    max_entries: int


@dataclass
class _Bucket:
    """Bounded per-key state -- recent monotonic attempt timestamps, a
    blocked-until monotonic timestamp, and a last-seen monotonic
    timestamp. Never a raw username, IP, or request value."""

    attempts: deque = field(default_factory=deque)
    blocked_until: float | None = None
    last_seen: float = 0.0


def normalize_source_identifier(host: str) -> str:
    """Normalizes a raw Request.client.host value for use as a
    rate-limit source key. A valid IPv4/IPv6 literal is normalized via
    ipaddress (deterministic canonical form, e.g. IPv6
    zero-compression); a nonblank non-IP host is lowercased and bounded
    in length instead. Pure string/IP-literal parsing only -- never a
    DNS lookup, never a network call. This function is never given a
    forwarding-header value -- only Request.client.host, which is the
    caller's responsibility to supply (Phase 6.1B3 section G)."""
    stripped = host.strip()
    try:
        return str(ipaddress.ip_address(stripped))
    except ValueError:
        return stripped.lower()[:_MAX_HOST_IDENTIFIER_LENGTH]


def _make_key(bucket_type: str, normalized_value: str) -> str:
    """Derives an opaque, fixed-length, collision-resistant key. The
    bucket type is folded into the hashed input (a NUL byte can never
    appear in a normalized username or IP/hostname string) AND used as
    an outer prefix, so a source key and a username key can never
    collide even if their normalized values happen to be identical
    strings. The resulting key is never returned to a caller, logged,
    or otherwise exposed -- it exists only as this limiter's own
    internal dictionary key."""
    digest = hashlib.sha256(f"{bucket_type}\0{normalized_value}".encode("utf-8")).hexdigest()
    return f"{bucket_type}:{digest}"


class LoginRateLimiter:
    """Process-local, thread-safe, bounded-memory sliding-window login
    attempt limiter with a fixed block period.

    Maintains two independent policies sharing one bounded key space:
    a source-identifier bucket (Request.client.host only) and a
    normalized-username bucket. A single threading.Lock guards every
    read-modify-write so a check-and-consume operation is atomic even
    under concurrent requests. Uses only time.monotonic() -- never
    wall-clock datetime -- so the sliding window and block period are
    immune to system clock adjustments. Never sleeps, never busy-waits,
    never starts a background thread or timer, and never persists state
    beyond this process's memory."""

    def __init__(self, policy: LoginRateLimitPolicy, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._policy = policy
        self._clock = clock
        self._lock = threading.Lock()
        # An OrderedDict lets the bounded opportunistic-cleanup pass
        # always inspect the least-recently-touched entries first
        # (front of the dict) in O(1) per entry, without ever scanning
        # the whole structure.
        self._buckets: "OrderedDict[str, _Bucket]" = OrderedDict()

    # ---- key derivation ---------------------------------------------------

    def source_key(self, source_identifier: str) -> str:
        return _make_key(_SOURCE_BUCKET_PREFIX, normalize_source_identifier(source_identifier))

    def username_key(self, username: str) -> str:
        return _make_key(_USERNAME_BUCKET_PREFIX, normalize_username(username))

    # ---- public check-and-consume ------------------------------------------

    def check_and_consume_source(self, source_identifier: str) -> None:
        """Checks and consumes one attempt against the source-identifier
        bucket. Callers must only invoke this when a source identifier is
        actually available (Request.client is not None and has a host) --
        this limiter never invents a shared "unknown source" bucket for
        missing source information."""
        self._check_and_consume(self.source_key(source_identifier), max_attempts=self._policy.ip_max_attempts)

    def check_and_consume_username(self, username: str) -> None:
        """Checks and consumes one attempt against the normalized-username
        bucket, reusing app.core.security.normalize_username() -- this
        module never duplicates username normalization."""
        self._check_and_consume(self.username_key(username), max_attempts=self._policy.username_max_attempts)

    def clear_username(self, username: str) -> None:
        """Clears only the username bucket -- called on a successful
        login. Never clears the source bucket: a client with valid
        credentials must not be able to create unlimited sessions or
        perform unlimited Argon2/database work from one source."""
        key = self.username_key(username)
        with self._lock:
            self._buckets.pop(key, None)

    # ---- internals ----------------------------------------------------------

    def _check_and_consume(self, key: str, *, max_attempts: int) -> None:
        with self._lock:
            now = self._clock()
            self._cleanup_locked(now)

            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._policy.max_entries:
                    raise LoginRateLimiterCapacityError("login rate limiter storage is full")
                bucket = _Bucket(last_seen=now)
                self._buckets[key] = bucket
            else:
                self._buckets.move_to_end(key)

            if bucket.blocked_until is not None:
                if now < bucket.blocked_until:
                    bucket.last_seen = now
                    raise LoginRateLimitExceeded(self._retry_after_seconds(bucket.blocked_until, now))
                # The block period has fully expired -- this key may
                # attempt again, starting from a clean window.
                bucket.blocked_until = None
                bucket.attempts.clear()

            window_start = now - self._policy.window_seconds
            while bucket.attempts and bucket.attempts[0] < window_start:
                bucket.attempts.popleft()

            bucket.attempts.append(now)
            bucket.last_seen = now

            if len(bucket.attempts) > max_attempts:
                bucket.blocked_until = now + self._policy.block_seconds
                raise LoginRateLimitExceeded(self._retry_after_seconds(bucket.blocked_until, now))

    @staticmethod
    def _retry_after_seconds(blocked_until: float, now: float) -> int:
        return max(int(math.ceil(blocked_until - now)), 1)

    def _is_evictable_locked(self, bucket: _Bucket, now: float) -> bool:
        if bucket.blocked_until is not None:
            return now >= bucket.blocked_until
        return (now - bucket.last_seen) >= self._policy.window_seconds

    def _cleanup_locked(self, now: float) -> None:
        """Opportunistic, strictly bounded cleanup -- inspects at most
        _CLEANUP_SCAN_LIMIT of the least-recently-touched entries and
        stops as soon as one is not safely evictable. Never evicts an
        actively blocked entry (blocked_until in the future) merely to
        make room -- see _is_evictable_locked()."""
        scanned = 0
        while self._buckets and scanned < _CLEANUP_SCAN_LIMIT:
            oldest_key, oldest_bucket = next(iter(self._buckets.items()))
            if not self._is_evictable_locked(oldest_bucket, now):
                break
            del self._buckets[oldest_key]
            scanned += 1


@lru_cache(maxsize=_LIMITER_CACHE_MAXSIZE)
def _cached_limiter(
    window_seconds: int,
    ip_max_attempts: int,
    username_max_attempts: int,
    block_seconds: int,
    max_entries: int,
) -> LoginRateLimiter:
    """Builds exactly one LoginRateLimiter per distinct policy-value
    tuple for the lifetime of this process. Keyed only by immutable
    primitive policy values -- never by a Settings object, which is not
    a stable cache key. Only ever called with already-validated values
    (Settings' own field validators already enforce the bounds
    contract), so this never needs to re-validate."""
    policy = LoginRateLimitPolicy(
        window_seconds=window_seconds,
        ip_max_attempts=ip_max_attempts,
        username_max_attempts=username_max_attempts,
        block_seconds=block_seconds,
        max_entries=max_entries,
    )
    return LoginRateLimiter(policy)


def get_login_rate_limiter(settings: Settings | None = None) -> LoginRateLimiter:
    """Returns the process-local, cached LoginRateLimiter for the given
    Settings' rate-limit policy, constructing it lazily on first use for
    a given policy and reusing the identical instance (and its
    in-memory state) on every subsequent call with the same policy
    values. A changed policy (e.g. a different configured window or
    attempt threshold) receives a distinct limiter instance. There is no
    HTTP endpoint, admin endpoint, or timer that clears this cache in
    production -- only the normal _cached_limiter.cache_clear()
    mechanism, used by tests only."""
    settings = settings or get_settings()
    return _cached_limiter(
        settings.AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        settings.AUTH_LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS,
        settings.AUTH_LOGIN_RATE_LIMIT_USERNAME_MAX_ATTEMPTS,
        settings.AUTH_LOGIN_RATE_LIMIT_BLOCK_SECONDS,
        settings.AUTH_LOGIN_RATE_LIMIT_MAX_ENTRIES,
    )
