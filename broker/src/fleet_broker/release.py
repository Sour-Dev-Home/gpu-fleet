"""The worker release the broker announces (ADR 0095). Installed workers and the notebook update to it on start,
and only to this repository's release asset with this SHA-256: a compromised broker config alone can point workers at
an older real release, never at other bytes. Set from Terraform's worker_release as FLEET_WORKER_RELEASE (JSON)."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

RELEASE_PREFIX = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
SHA256 = re.compile(r"[0-9a-f]{64}")
KEYS = {"version", "app_url", "app_sha256"}


@dataclass(frozen=True)
class WorkerRelease:
    version: str
    app_url: str
    app_sha256: str


def app_url_for(version: str) -> str:
    return f"{RELEASE_PREFIX}worker-v{version}/fleet-worker-app-{version}.zip"


def parse_worker_release(raw: str) -> WorkerRelease | None:
    """None when empty (nothing announced); a ValueError naming FLEET_WORKER_RELEASE for anything malformed."""
    raw = raw.strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError(
            "FLEET_WORKER_RELEASE must be JSON: version, app_url, app_sha256"
        ) from None
    if (
        not isinstance(data, dict)
        or set(data) != KEYS
        or not all(isinstance(v, str) for v in data.values())
    ):
        raise ValueError(
            "FLEET_WORKER_RELEASE must hold exactly version, app_url and app_sha256, as strings"
        )
    version = data["version"]
    if not VERSION.fullmatch(version):
        raise ValueError(f"FLEET_WORKER_RELEASE version must look like 0.0.13, got {version!r}")
    if data["app_url"] != app_url_for(version):
        raise ValueError(f"FLEET_WORKER_RELEASE app_url must be {app_url_for(version)}")
    if not SHA256.fullmatch(data["app_sha256"]):
        raise ValueError("FLEET_WORKER_RELEASE app_sha256 must be 64 lower-case hex characters")
    return WorkerRelease(version, data["app_url"], data["app_sha256"])


def worker_release_from_env(env: Mapping[str, str]) -> WorkerRelease | None:
    return parse_worker_release(env.get("FLEET_WORKER_RELEASE", ""))
