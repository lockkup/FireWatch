"""Bootstrap-admin creation script for FireWatch (Phase 2.4a).

Creates exactly one FireWatch `app_user` administrator account. This is
the ONLY way to create the first admin account in Phase 2.4a -- no
user-management API endpoint exists yet (that belongs to a later phase).

Usage (from the repository root):

    python scripts/create_admin.py

You will be prompted for a username and password interactively via
`getpass` -- the password is never echoed to the terminal and can never
be supplied as a command-line argument. Password confirmation is
required.

This script:
- never prints the password or the computed password hash anywhere
- applies the exact same length/role validation (AppUserCreate) and
  Argon2 hashing (app.core.security.hash_password) used by production code
- refuses to run against any database that does not pass FireWatch's
  existing assert_firewatch_database() safety check
- rejects a duplicate username safely, without ever revealing anything
  about an existing account beyond "this username is taken"
- has no relationship whatsoever to GUTS ESS -- it only ever touches
  FireWatch's own app_user table
- does not run anything on import -- only when executed directly

Not executed as part of any automated test or CI step.
"""

import getpass
import sys
from pathlib import Path

# This script lives at the repository root (matching the existing
# scripts/import_district_boundary.py etc. convention documented in
# README.md section 22), not inside backend/ -- so backend/ is added to
# sys.path here to make `app.*` importable regardless of the caller's
# working directory or PYTHONPATH.
_BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from pydantic import ValidationError  # noqa: E402

from app.core.database import assert_firewatch_database, get_session_factory  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.user import AppUser  # noqa: E402
from app.repositories.user_repository import UserRepository  # noqa: E402
from app.schemas.user import AppUserCreate  # noqa: E402
from app.services.audit_service import (  # noqa: E402
    AUDIT_ACTION_BOOTSTRAP_ADMIN_CREATED,
    AUDIT_RESULT_SUCCESS,
    CLI_HTTP_METHOD,
    CLI_ROUTE,
    RESOURCE_TYPE_APP_USER,
    AuditService,
    build_audit_context,
)


def _prompt_for_new_admin() -> AppUserCreate:
    username = input("Username: ").strip()
    password = getpass.getpass("Password: ")
    confirm_password = getpass.getpass("Confirm password: ")

    if password != confirm_password:
        print("Passwords do not match. Aborting.", file=sys.stderr)
        raise SystemExit(1)

    try:
        return AppUserCreate(username=username, password=password, role="admin")
    except ValidationError as exc:
        # Never print the exception object or its rendered form here --
        # pydantic's ValidationError includes each field's rejected raw
        # input, which for the password field would print the submitted
        # plaintext password straight to the terminal.
        print("Invalid admin account input. Check the username and password requirements.", file=sys.stderr)
        raise SystemExit(1) from exc


def create_admin() -> None:
    # Refuse to run at all unless the configured target is unambiguously
    # firewatch_db -- the same guard every other database-touching entry
    # point in this project (get_engine(), migrations/env.py) already
    # relies on.
    assert_firewatch_database()

    payload = _prompt_for_new_admin()

    session_factory = get_session_factory()
    db = session_factory()
    try:
        repository = UserRepository(db)
        if repository.find_by_username(payload.username) is not None:
            print(f"Username {payload.username!r} already exists. Aborting.", file=sys.stderr)
            raise SystemExit(1)

        user = AppUser(
            username=payload.username,
            email=payload.email,
            password_hash=hash_password(payload.password),
            role=payload.role,
        )
        repository.add_user(user)

        # The audit row is added to the same (not-yet-committed)
        # transaction as the new admin account -- one db.commit() below
        # persists both together, so no audit row can ever claim success
        # if the user creation itself is rolled back.
        audit_context = build_audit_context(
            request_id=None,
            http_method=CLI_HTTP_METHOD,
            route=CLI_ROUTE,
            source_ip=None,
            user_agent=None,
        )
        AuditService(db).record(
            action=AUDIT_ACTION_BOOTSTRAP_ADMIN_CREATED,
            resource_type=RESOURCE_TYPE_APP_USER,
            resource_id=str(user.user_id),
            result=AUDIT_RESULT_SUCCESS,
            context=audit_context,
            actor_user_id=user.user_id,
        )

        db.commit()
        print(f"Admin account {payload.username!r} created (user_id={user.user_id}).")
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    create_admin()
