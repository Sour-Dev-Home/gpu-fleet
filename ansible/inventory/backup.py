#!/usr/bin/env python3
"""Inventory for the review-backup container (ADR 0060): one host, one LAN address, from the environment.

The address is never written to a file: pass it for the run (the runbook shows the command), taken from Terraform's
`backup` output in infra/homelab:

    FLEET_BACKUP_HOST=<address> ansible-inventory -i inventory/backup.py --list

The container's only login is root with the fleet key (cloud-init-style, set by Terraform), so that is the user.
"""

import ipaddress
import json
import os
import sys

NAME = "fleet-backup"


def inventory(raw: str | None) -> dict:
    if not raw:
        raise SystemExit("FLEET_BACKUP_HOST is not set: see the runbook, 'Review backups'")
    try:
        ip = ipaddress.IPv4Address(raw.strip())
    except ipaddress.AddressValueError:
        raise SystemExit(f"{raw!r} is not an IPv4 address") from None
    odd = (
        ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved
    )
    if not ip.is_private or odd:
        raise SystemExit(f"{ip} is not a LAN address")
    hostvars = {NAME: {"ansible_host": str(ip), "ansible_user": "root"}}
    return {"backup": {"hosts": [NAME]}, "_meta": {"hostvars": hostvars}}


def main(argv: list[str], env: dict[str, str]) -> int:
    inv = inventory(env.get("FLEET_BACKUP_HOST"))
    if argv[1:2] == ["--host"]:
        host = argv[2] if len(argv) > 2 else ""
        print(json.dumps(inv["_meta"]["hostvars"].get(host, {})))
    else:
        print(json.dumps(inv))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, dict(os.environ)))
