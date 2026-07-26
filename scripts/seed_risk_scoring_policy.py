"""Idempotent phase3a-v1 risk-scoring-policy seed script for FireWatch
(Phase 3B1 -- Risk Scoring Policy Persistence Foundation).

Registers the approved Phase 3A "phase3a-v1" policy (via the existing
app.rules.risk_rule_engine.build_phase3a_v1_policy() builder) and
activates it -- but only when doing so is unambiguously safe:

- If phase3a-v1 is not yet registered, it is registered (initially
  inactive, exactly like every other RiskScoringPolicyService.register_policy()
  caller).
- If phase3a-v1 is already registered with the exact same stored values,
  registration is a no-op (idempotent) -- this script never overwrites
  an existing policy.
- If phase3a-v1 is registered with *different* stored values (a data
  inconsistency that should never happen from this script alone),
  registration safely fails and nothing is changed.
- If no policy is currently active, phase3a-v1 is activated.
- If phase3a-v1 is already the active policy, this is a no-op success.
- If a *different* policy is already active, this script stops safely
  without deactivating it and without activating phase3a-v1 -- switching
  the active policy is always a deliberate, separate operation, never an
  automatic side effect of seeding.

Usage (from the repository root):

    python scripts/seed_risk_scoring_policy.py

Exit codes:
    0  success -- registered/activated, or already correctly configured
    1  operational/persistence failure (unexpected database error)
    2  configuration/safety conflict (unsafe database target, a
       different policy already active, or a conflicting stored
       phase3a-v1)

This script:
- refuses to run against any database that does not pass FireWatch's
  existing assert_firewatch_database() safety check
- never prints DATABASE_URL, a password, a username, a host, a raw
  driver/exception message, or any backend/.env value -- only fixed,
  safe, categorical status text (and the policy_version string, which
  is a non-secret constant embedded in this script itself)
- does not run anything on import -- only when executed directly
- is never invoked from a migration, application startup, or worker
  startup -- registering/activating a scoring policy is always this
  script's own explicit, deliberate action

Not executed as part of any automated test or CI step.
"""

import sys
from pathlib import Path

# This script lives at the repository root (matching the existing
# scripts/create_admin.py etc. convention documented in README.md
# section 22), not inside backend/ -- so backend/ is added to sys.path
# here to make `app.*` importable regardless of the caller's working
# directory or PYTHONPATH.
_BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.database import (  # noqa: E402
    UnsafeDatabaseTargetError,
    assert_firewatch_database,
    get_session_factory,
)
from app.repositories.risk_scoring_policy_repository import RiskScoringPolicyRepository  # noqa: E402
from app.rules.risk_rule_engine import build_phase3a_v1_policy  # noqa: E402
from app.services.risk_scoring_policy_service import (  # noqa: E402
    PolicyVersionConflictError,
    RiskPolicyActivationConflictError,
    RiskScoringPolicyPersistenceError,
    RiskScoringPolicyService,
)

_EXIT_SUCCESS = 0
_EXIT_OPERATIONAL_FAILURE = 1
_EXIT_CONFIGURATION_CONFLICT = 2


def seed_risk_scoring_policy() -> int:
    # Refuse to run at all unless the configured target is unambiguously
    # firewatch_db -- the same guard every other database-touching entry
    # point in this project (get_engine(), migrations/env.py,
    # scripts/create_admin.py) already relies on.
    try:
        assert_firewatch_database()
    except UnsafeDatabaseTargetError as exc:
        # assert_firewatch_database()'s own message is already designed
        # to be safe (never includes the URL's password) -- see
        # tests/test_database_safety.py.
        print(str(exc), file=sys.stderr)
        return _EXIT_CONFIGURATION_CONFLICT

    policy = build_phase3a_v1_policy()

    session_factory = get_session_factory()
    db = session_factory()
    try:
        service = RiskScoringPolicyService(db)

        try:
            record = service.register_policy(policy)
        except PolicyVersionConflictError:
            print(
                f"risk scoring policy {policy.policy_version!r} is already registered "
                "with different stored values; refusing to overwrite it.",
                file=sys.stderr,
            )
            return _EXIT_CONFIGURATION_CONFLICT
        except RiskScoringPolicyPersistenceError:
            print("risk scoring policy registration failed unexpectedly.", file=sys.stderr)
            return _EXIT_OPERATIONAL_FAILURE

        repository = RiskScoringPolicyRepository(db)
        active = repository.get_active()

        if active is not None and active.policy_id != record.policy_id:
            print(
                "a different risk scoring policy is already active; refusing to "
                "deactivate it or activate phase3a-v1 automatically.",
                file=sys.stderr,
            )
            return _EXIT_CONFIGURATION_CONFLICT

        if active is not None and active.policy_id == record.policy_id:
            print(f"risk scoring policy {policy.policy_version!r} is already active; nothing to do.")
            return _EXIT_SUCCESS

        try:
            service.activate_policy(record.policy_id)
        except RiskPolicyActivationConflictError:
            print(
                "risk scoring policy activation conflicted with a concurrent change.",
                file=sys.stderr,
            )
            return _EXIT_CONFIGURATION_CONFLICT
        except RiskScoringPolicyPersistenceError:
            print("risk scoring policy activation failed unexpectedly.", file=sys.stderr)
            return _EXIT_OPERATIONAL_FAILURE

        print(f"risk scoring policy {policy.policy_version!r} registered and activated.")
        return _EXIT_SUCCESS
    except Exception as exc:  # noqa: BLE001 -- top-level script boundary only, see module docstring
        # A truly unexpected failure outside RiskScoringPolicyService's
        # own safe exception types -- never print str(exc) (it could be
        # raw driver/connection text), only the exception's class name.
        print(f"unexpected error: {type(exc).__name__}", file=sys.stderr)
        return _EXIT_OPERATIONAL_FAILURE
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(seed_risk_scoring_policy())
