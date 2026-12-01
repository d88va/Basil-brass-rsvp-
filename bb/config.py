"""Settings read from environment variables at call time (so tests can change them)."""
from __future__ import annotations

import os


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def database_url() -> str:
    return env("DATABASE_URL")


def sqlite_path() -> str:
    return env("SQLITE_PATH", "basil_brass.db")


def time_scale() -> float:
    try:
        return max(1.0, float(env("TIME_SCALE", "1")))
    except ValueError:
        return 1.0


def adapter() -> str:
    """memory (demo, no real mail) or gmail (OAuth refresh token)."""
    return env("ADAPTER", "memory").lower()


MAX_REMINDERS = 2
MAX_CLARIFICATIONS = 1
