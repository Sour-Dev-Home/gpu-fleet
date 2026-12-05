"""`fleet-progress`: watch a batch of jobs through the broker's read-only progress view (ADR 0038).

  fleet-progress                 the recent batches, one line each
  fleet-progress BATCH           the batch's states, rate, ETA, workers and stuck signals, once
  fleet-progress BATCH --watch   the same every 10 s until done + dead + cancelled == total, then exit 0

Reads FLEET_VIEWER_TOKEN (a registry token with role "viewer", scripts/new-worker-token.ps1 -Role viewer)
and FLEET_BROKER_URL (default http://127.0.0.1:8000). The same URL rules as fleet-enqueue: plain http
only to loopback, or with FLEET_ALLOW_HTTP=1 to a single-label name; redirects are never followed.
Exit codes: 0 fine (or the watched batch finished), 1 the broker said no, 2 bad usage or configuration.
Standard library only.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

from . import enqueue

REFRESH_SECONDS = 10
BATCH = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # the broker's rule for a batch label
TRANSIENT = (0, 429, 503)  # worth another look when watching
_sleep = time.sleep  # injectable for tests


def fetch(
    base_url: str, token: str, path: str, allow_http: bool = False
) -> tuple[int, dict | None]:
    """GET `path` with the viewer token. (status, parsed JSON body or None); status 0 means no answer."""
    enqueue.check_url(base_url, allow_http, "viewer")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with enqueue._open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        return 0, None
    except ValueError:
        # http.client's "Invalid header value b'Bearer <token>'" would put the token in a traceback.
        raise ValueError("the request could not be sent (invalid header or URL)") from None


def duration(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{s % 3600 // 60:02d}m"


def _ago(at: float | None, now: float) -> str:
    return "never" if at is None else f"{duration(max(0.0, now - at))} ago"


def finished(d: dict) -> bool:
    s = d["states"]
    return s["done"] + s["dead"] + s["cancelled"] == d["total"]


_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f  ]")


def clean(value):
    """Every string the server sent, control characters (C0, DEL, C1: ESC starts a terminal
    escape sequence) replaced by '?', so a worker or job name cannot drive the terminal."""
    if isinstance(value, str):
        return _CONTROL.sub("?", value)
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}
    return value


def render_batch(d: dict) -> str:
    d = clean(d)
    s, now = d["states"], d["as_of"]
    rate = d["rate_per_second"] * 60
    eta = (
        "ETA unknown (nothing done in the last 15 min)"
        if d["eta_seconds"] is None
        else (f"ETA {duration(d['eta_seconds'])}")
    )
    lines = [
        f"batch {d['batch']}: {d['total']} jobs",
        "  "
        + "  ".join(
            f"{name} {s[name]}" for name in ("queued", "leased", "done", "dead", "cancelled")
        ),
        f"  rate {rate:.2f}/min ({d['done_last_15m']} done in the last 15 min), {eta}",
        "  classes " + ", ".join(f"{k} {v}" for k, v in sorted(d["data_classes"].items())),
        "  models  " + ", ".join(f"{k} {v}" for k, v in sorted(d["models"].items())),
    ]
    if d["workers"]:
        width = max(len(w["name"]) for w in d["workers"])
        lines.append(f"  {'worker'.ljust(width)}  done  last activity")
        lines += [
            f"  {w['name'].ljust(width)}  {w['done']:>4}  {_ago(w['last_activity'], now)}"
            for w in d["workers"]
        ]
    if d.get("scenes"):  # done/total per scene (ADR 0039); absent from an older broker
        lines.append("  scenes")
        lines += [f"    {s['scene']}  {s['done']}/{s['total']} done" for s in d["scenes"]]
    stuck = d["stuck"]
    if not (stuck["retried"] or stuck["dead"] or stuck["expired_leases"]):
        lines.append("  stuck: nothing")
    else:
        lines.append(f"  stuck: {stuck['retried']} jobs tried 2 or more times")
        for j in stuck["dead"]:
            who = j["last_leased_by"] or "unknown"
            # A job that died by /fail has a last_error (absent from an older broker); one with
            # none ran out of leases without a word from its worker.
            how = f"failed: {j['last_error']}" if j.get("last_error") else "lease expired"
            lines.append(
                f"    dead {j['job_id']}: {j['attempts']} attempts, last held by {who}, {how}"
            )
        for e in stuck["expired_leases"]:
            n = e["jobs"]
            lines.append(
                f"    {e['worker']} holds {n} job{'s' if n != 1 else ''} with an expired lease"
            )
    return "\n".join(lines)


def render_list(d: dict) -> str:
    rows = clean(d)["batches"]
    if not rows:
        return "no batches"
    width = max(len(b["batch"]) for b in rows)
    head = f"{'batch'.ljust(width)}  {'total':>5}  queued leased  done  dead cancelled"
    lines = [head]
    for b in rows:
        s = b["states"]
        lines.append(
            f"{b['batch'].ljust(width)}  {b['total']:>5}  {s['queued']:>6} {s['leased']:>6} "
            f"{s['done']:>5} {s['dead']:>5} {s['cancelled']:>9}"
        )
    return "\n".join(lines)


def viewer_config(env: dict[str, str]) -> tuple[str, str, bool]:
    """(base_url, token, allow_http) from the environment, checked. Shared by fleet-progress,
    fleet-timeline and fleet-dash. ValueError messages never contain the token."""
    token = env.get("FLEET_VIEWER_TOKEN", "").strip()  # a secret store may add "\n"
    if not token:
        raise ValueError("missing FLEET_VIEWER_TOKEN")
    if not (token.isascii() and token.isprintable() and " " not in token):
        raise ValueError("FLEET_VIEWER_TOKEN has spaces or control characters")  # never echoed
    base_url = env.get("FLEET_BROKER_URL", "http://127.0.0.1:8000")
    allow_http = env.get("FLEET_ALLOW_HTTP") == "1"
    enqueue.check_url(base_url, allow_http, "viewer")
    return base_url, token, allow_http


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    p = argparse.ArgumentParser(prog="fleet-progress", description="Show a batch's progress.")
    p.add_argument("batch", nargs="?", help="the batch label; without it, list recent batches")
    p.add_argument(
        "--watch", action="store_true", help="refresh every 10 s until the batch is finished"
    )
    args = p.parse_args(argv)

    def fail(message: str, code: int = 2) -> int:
        print(f"fleet-progress: {message}", file=sys.stderr)
        return code

    if args.batch is None and args.watch:
        return fail("--watch needs a batch")
    if args.batch is not None and not BATCH.fullmatch(args.batch):
        return fail("a batch is lowercase letters, digits and '-', at most 63 characters")
    try:
        base_url, token, allow_http = viewer_config(env)
        while True:
            status, body = fetch(
                base_url, token, f"/batches/{args.batch}" if args.batch else "/batches", allow_http
            )
            if status == 200 and body is not None:
                print(render_batch(body) if args.batch else render_list(body))
                if not args.watch or finished(body):
                    return 0
            elif status == 404:
                return fail(
                    f"no such batch (or none of its jobs is within this token's clearance): {args.batch}",
                    1,
                )
            elif args.watch and status in TRANSIENT:
                print(
                    f"fleet-progress: status {status or 'no answer'}, trying again", file=sys.stderr
                )
            else:
                return fail(f"the broker answered {status or 'nothing'}", 1)
            _sleep(REFRESH_SECONDS)
    except ValueError as e:  # messages here never contain the token
        return fail(str(e))


if __name__ == "__main__":
    sys.exit(main())
