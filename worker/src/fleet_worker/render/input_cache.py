"""Job inputs cached by sha256 (ADR 0094 amendment, 2026-12-07): a machine that takes several chunks of one scene
downloads its archive once.

Only `open` render archives come through here. Footage is never cached: pass 1 deletes its clip at once (Q157).
An entry is re-hashed on every reuse (a 200 MiB archive hashes in well under a second) and downloaded again if it
does not match. Past the cap, the least recently used entries go first (a hit refreshes its time); the entry just
fetched always stays, so one archive bigger than the cap still renders."""

import hashlib
import logging
import os
import re
import secrets
from collections.abc import Callable, Mapping
from pathlib import Path

from ..loop import InputMismatch

log = logging.getLogger(__name__)
DEFAULT_MAX_BYTES = 5 * 1024**3
_HEX = re.compile(r"[0-9a-f]{64}")


def max_bytes_from_env(env: Mapping[str, str]) -> int:
    raw = env.get("FLEET_INPUT_CACHE_GB", "").strip()
    if not raw:
        return DEFAULT_MAX_BYTES
    if not (raw.isascii() and raw.isdigit()) or int(raw) < 1:
        raise SystemExit(
            f"fleet-worker: FLEET_INPUT_CACHE_GB must be a whole number of 1 or more, not {raw!r}"
        )
    return int(raw) * 1024**3


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class InputCache:
    def __init__(self, root: Path, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.root, self.max_bytes = Path(root), max_bytes

    def get(self, sha256: str, fetch: Callable[[Path], None]) -> Path:
        """The cached file holding the input `sha256`; `fetch(dest)` downloads it when it is absent or corrupt."""
        if not _HEX.fullmatch(sha256):
            raise ValueError("an input cache entry is named by a lowercase sha256")
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / sha256
        if path.is_file():
            if _sha256_file(path) == sha256:
                os.utime(path)  # most recently used
                return path
            log.warning("a cached input failed its hash check; downloading it again")
            path.unlink(missing_ok=True)
        part = self.root / f".{sha256}.{secrets.token_hex(4)}.part"
        try:
            fetch(part)
            if _sha256_file(part) != sha256:
                raise InputMismatch("the fetched input does not hash to its sha256")
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)
        self._evict(keep=path)
        return path

    def _evict(self, keep: Path) -> None:
        entries = []
        for p in self.root.iterdir():
            if _HEX.fullmatch(p.name) and p.is_file():
                try:
                    st = p.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, p))
        total = sum(size for _, size, _ in entries)
        for _, size, p in sorted(entries):
            if total <= self.max_bytes:
                break
            if p == keep:
                continue
            try:
                p.unlink()
                total -= size
            except OSError:
                # in use by another worker on this machine (Windows): try again next time
                pass
