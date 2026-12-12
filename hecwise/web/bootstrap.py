"""Initial web accounts, created when the web server starts on an empty account database.

The passwords come from HECWISE_INIT_ADMIN_PASSWORD / HECWISE_INIT_STUDENT_PASSWORD (e.g. in .env).
Nothing is generated or printed here: an account whose variable is unset is simply not created.
Bootstrapping happens only while the database has no account at all, so an account deleted later
from the administration page does not come back at the next restart.
"""
from __future__ import annotations

import os

from hecwise.web.appdb import AppDB
from hecwise.web.passwords import password_problem

# (username, role, display name, environment variable)
INITIAL_ACCOUNTS = [("admin", "admin", "Administrator", "HECWISE_INIT_ADMIN_PASSWORD"),
                    ("student", "student", "Demo Student", "HECWISE_INIT_STUDENT_PASSWORD")]


def bootstrap_accounts(db: AppDB, environ=os.environ) -> list[str]:
    """Create the initial accounts if the database has none. Returns log lines (no secrets)."""
    if db.list_users():
        return []
    notes = []
    for username, role, display, env in INITIAL_ACCOUNTS:
        password = (environ.get(env) or "").strip()
        if not password:
            notes.append(f"{username}: not created ({env} is not set)")
            continue
        problem = password_problem(password, username)
        if problem:
            notes.append(f"{username}: NOT created, {env} is refused: {problem}")
            continue
        db.create_user(username, password, role, display)
        db.audit(None, "user_created", username, {"role": role, "via": "first start"})
        notes.append(f"{username}: created ({role}), password from {env}")
    return notes
