#!/usr/bin/env python3
"""Dynamic inventory for the homelab workers (ADR 0036, Q138): no address is ever written to a file.

scripts/ansible-fleet.ps1 reads Terraform's `workers` output (infra/homelab) and passes it in as
FLEET_HOMELAB_WORKERS, a JSON object of name -> IPv4 address. This prints Ansible's inventory JSON:

    ansible-inventory -i inventory/homelab.py --list
"""

import ipaddress
import json
import os
import re
import sys

NAME = re.compile(r"fleet-hl-\d{1,2}")


def inventory(raw: str | None) -> dict:
    if not raw:
        raise SystemExit(
            "FLEET_HOMELAB_WORKERS is not set: run Ansible through scripts/ansible-fleet.ps1"
        )
    try:
        workers = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SystemExit(f"FLEET_HOMELAB_WORKERS is not JSON: {e.msg}") from None
    if not isinstance(workers, dict) or not workers:
        raise SystemExit("FLEET_HOMELAB_WORKERS must be a non-empty JSON object of name -> address")
    hostvars = {}
    for name, address in sorted(workers.items()):
        if not NAME.fullmatch(name):
            raise SystemExit(f"unexpected worker name {name!r}: expected fleet-hl-<n>")
        try:
            if not isinstance(address, str):  # IPv4Address(5) would quietly be 0.0.0.5
                raise TypeError
            ip = ipaddress.IPv4Address(address)
        except (ipaddress.AddressValueError, TypeError):
            raise SystemExit(f"{name}: {address!r} is not an IPv4 address") from None
        # is_private alone also accepts loopback, 0.0.0.0, link-local and reserved ranges.
        odd = (
            ip.is_loopback
            or ip.is_link_local
            or ip.is_unspecified
            or ip.is_multicast
            or ip.is_reserved
        )
        if not ip.is_private or odd:
            raise SystemExit(f"{name}: {ip} is not a LAN address")
        hostvars[name] = {"ansible_host": str(ip)}
    return {
        "homelab": {"hosts": sorted(hostvars)},
        "_meta": {"hostvars": hostvars},
    }


def main(argv: list[str], env: dict[str, str]) -> int:
    inv = inventory(env.get("FLEET_HOMELAB_WORKERS"))
    if argv[1:2] == ["--host"]:
        host = argv[2] if len(argv) > 2 else ""
        print(json.dumps(inv["_meta"]["hostvars"].get(host, {})))
    else:
        print(json.dumps(inv))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, dict(os.environ)))
