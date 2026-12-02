"""Named worker tokens, each with its own clearance (ADR 0029, Q102).

The registry holds SHA-256 digests, never tokens: a leaked environment variable or secret
version gives an attacker a list of hashes of 32-byte random values, which is no use for
logging in. The broker hashes the presented bearer token and compares it with every entry.

    {"tokens": [{"name": "pc", "sha256": "<64 hex>", "clearance": ["footage", "derived"]}]}

`scripts/new-worker-token.ps1` makes the token and prints its entry.

An entry may add `"role": "scaler"` (Q116): a token that can read `GET /queue` for its own clearance and do
nothing else. KEDA uses one to scale Kubernetes workers. `"role": "viewer"` (ADR 0038) is a token that can read
`GET /batches` and `GET /batches/{batch}` (progress, counted within its clearance) and nothing else.
Without `role`, an entry is a worker.

An entry may add `"max_leases": N` (ADR 0044): the token holds at most N unexpired leases at once; at the cap
POST /lease answers 204, as for an empty queue. Contributor entries get 1 (scripts/new-invite.ps1).
"""

import hashlib
import hmac
import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

NAME = re.compile(r"[a-z0-9-]{1,32}")
DIGEST = re.compile(r"[0-9a-f]{64}")
LEGACY_NAME = "default"
MAX_ENTRIES = 64  # a sanity bound: every request is compared with every entry
_ENTRY_KEYS = {"name", "sha256", "clearance"}
_OPTIONAL_KEYS = {"role", "max_leases"}
MAX_LEASES_LIMIT = 1000  # a sanity bound, far above what one worker can hold
WORKER, SCALER, VIEWER = "worker", "scaler", "viewer"
ROLES = frozenset({WORKER, SCALER, VIEWER})


@dataclass(frozen=True)
class WorkerToken:
    name: str
    digest: bytes  # SHA-256 of the token, 32 bytes
    clearance: frozenset[str]
    role: str = WORKER  # a scaler token reads GET /queue, a viewer GET /batches, and nothing else
    max_leases: int | None = None  # unexpired leases held at once (ADR 0044); None: no cap


def digest_of(token: str) -> bytes:
    return hashlib.sha256(token.encode("latin-1")).digest()


def legacy_entries(tokens: Sequence[str], clearance: Collection[str]) -> list[WorkerToken]:
    """FLEET_WORKER_TOKEN (+ _PREVIOUS) with the one global clearance: entries named "default"."""
    for (
        t
    ) in tokens:  # presented tokens are latin-1 header text; a configured one must be plain ASCII
        if not t.isascii():
            raise ValueError("worker token must be ASCII")
    return [WorkerToken(LEGACY_NAME, digest_of(t), frozenset(clearance)) for t in tokens]


def parse_registry(raw: str, data_classes: Collection[str]) -> list[WorkerToken]:
    """The FLEET_WORKER_TOKENS JSON. Any problem raises ValueError, which stops startup. The
    messages name the entry's position and field, never the text (it is secret-store content)."""
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"FLEET_WORKER_TOKENS is not valid JSON ({type(exc).__name__})") from None
    if not isinstance(doc, dict) or set(doc) != {"tokens"} or not isinstance(doc["tokens"], list):
        raise ValueError('FLEET_WORKER_TOKENS must be {"tokens": [...]}')
    items = doc["tokens"]
    if not items:
        raise ValueError("FLEET_WORKER_TOKENS has no tokens")
    if len(items) > MAX_ENTRIES:
        raise ValueError(f"FLEET_WORKER_TOKENS has more than {MAX_ENTRIES} tokens")
    entries: list[WorkerToken] = []
    for i, item in enumerate(items):
        where = f"worker token #{i}"
        if not isinstance(item, dict) or set(item) - _OPTIONAL_KEYS != _ENTRY_KEYS:
            raise ValueError(
                f"{where}: needs exactly name, sha256 and clearance"
                " (and optionally role and max_leases)"
            )
        name, digest, clearance = item["name"], item["sha256"], item["clearance"]
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError(f"{where}: name must match [a-z0-9-]{{1,32}}")
        where = f"worker token {name!r}"
        if any(e.name == name for e in entries):
            raise ValueError(f"{where}: duplicate name")
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise ValueError(f"{where}: sha256 must be 64 lowercase hex characters")
        if any(hmac.compare_digest(e.digest, bytes.fromhex(digest)) for e in entries):
            raise ValueError(f"{where}: sha256 is already used by another token")
        if (
            not isinstance(clearance, list)
            or not clearance
            or not all(isinstance(c, str) for c in clearance)
            or not set(clearance) <= set(data_classes)
        ):
            raise ValueError(
                f"{where}: clearance must be a non-empty subset of {sorted(data_classes)}"
            )
        role = item.get("role", WORKER)
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError(f"{where}: role must be one of {sorted(ROLES)}")
        max_leases = item.get("max_leases")
        if "max_leases" in item:
            # type() is int, not isinstance: True is an int to Python and must not mean 1 here.
            if type(max_leases) is not int or not 1 <= max_leases <= MAX_LEASES_LIMIT:
                raise ValueError(
                    f"{where}: max_leases must be a whole number from 1 to {MAX_LEASES_LIMIT}"
                )
            if role != WORKER:
                raise ValueError(f"{where}: max_leases applies to worker tokens only")
        entries.append(
            WorkerToken(name, bytes.fromhex(digest), frozenset(clearance), role, max_leases)
        )
    return entries


class Registry:
    def __init__(self, entries: Sequence[WorkerToken]) -> None:
        self.entries = tuple(entries)

    def __len__(self) -> int:
        return len(self.entries)

    def identify(self, authorization: str) -> WorkerToken | None:
        """The entry whose token this `Authorization: Bearer <token>` header carries, or None.

        Constant time in the token, and every entry is compared (no early exit). The header is
        Starlette's latin-1 decoding, so encoding it back is lossless and never raises."""
        prefix = "Bearer "
        well_formed = authorization.startswith(prefix) and len(authorization) > len(prefix)
        given = digest_of(authorization[len(prefix) :] if well_formed else "")
        found: WorkerToken | None = None
        for entry in self.entries:
            if hmac.compare_digest(given, entry.digest) and well_formed:
                found = entry
        return found

    def is_worker(self, authorization: str) -> bool:
        """A worker token, not a scaler: whose trace context the broker accepts (ADR 0018)."""
        entry = self.identify(authorization)
        return entry is not None and entry.role == WORKER
