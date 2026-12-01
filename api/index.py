"""Vercel entrypoint (ASGI). All routes are rewritten here by vercel.json."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from basil_brass.app import create_app  # noqa: E402

app = create_app(start_runner=False)
