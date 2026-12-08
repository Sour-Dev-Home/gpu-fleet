"""Where render pieces are cached: FLEET_CACHE, else the platform's cache folder (ADR 0094)."""

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def cache_root(env: Mapping[str, str] = os.environ, windows: bool | None = None) -> Path:
    """FLEET_CACHE if set; else %LOCALAPPDATA%\\fleet on Windows, $XDG_CACHE_HOME/fleet (default ~/.cache/fleet)
    elsewhere."""
    given = env.get("FLEET_CACHE", "").strip()
    if given:
        return Path(given)
    windows = sys.platform == "win32" if windows is None else windows
    home = Path(env.get("USERPROFILE" if windows else "HOME") or Path.home())
    if windows:
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "fleet"
    return Path(env.get("XDG_CACHE_HOME") or home / ".cache") / "fleet"
