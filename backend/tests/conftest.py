"""Shared pytest fixtures for the entire backend/tests suite.

This file exists solely for test-to-test isolation of process-local,
in-memory state introduced by app.core.login_rate_limiter (Phase 6.1B3
-- Bounded Login Rate Limiting). FastAPI's TestClient reports a fixed
synthetic client host ("testclient") for every in-process request, so
without this reset every test across the whole suite that ever calls
POST /api/auth/login would share one process-local source-IP bucket in
the rate limiter's cache -- accumulating attempts across unrelated test
files and eventually tripping spurious HTTP 429 responses. Clearing the
limiter factory's cache before and after every test guarantees each
test starts from a completely fresh, empty limiter. No production code
lives here.
"""

import pytest

import app.core.login_rate_limiter as login_rate_limiter


@pytest.fixture(autouse=True)
def _reset_login_rate_limiter_cache():
    login_rate_limiter._cached_limiter.cache_clear()
    yield
    login_rate_limiter._cached_limiter.cache_clear()
