"""Where things are kept.

STATE    survives a restart: the sign-in browser profile and the site maps
RUNTIME  is memory-backed and gone at logout: site sessions and open pages, so
         grades, fees and session cookies are not left lying on the disk
"""
from __future__ import annotations

import os
from pathlib import Path

STATE = Path(os.environ.get("BITS_STATE", "~/.local/state/bits-mcp")).expanduser()


def _runtime() -> Path:
    if "BITS_STATE" in os.environ:
        return STATE / "run"
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    return base / "bits-mcp" if base.is_dir() and os.access(base, os.W_OK) else STATE / "run"


RUNTIME = _runtime()
