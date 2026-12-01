"""Settings read from environment variables at call time (so tests can change them)."""
from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv() -> None:
    """Read .env.local / .env (git-ignored) for local runs; real environment variables win."""
    root = Path(__file__).resolve().parent.parent
    for name in (".env.local", ".env"):
        f = root / name
        if f.is_file():
            for line in f.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.split(" #")[0].strip())


def _keychain(service: str) -> str:
    """macOS Keychain (encrypted at rest): lets a local run use a key that is stored on no disk file."""
    import subprocess
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


_load_dotenv()
if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("VERCEL"):
    _k = _keychain("basil-brass-gemini")
    if _k:
        os.environ["GEMINI_API_KEY"] = _k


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
