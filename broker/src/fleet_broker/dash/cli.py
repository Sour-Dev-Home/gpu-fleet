"""`fleet-dash`: one batch as a live local page or a static snapshot (ADR 0057).

  fleet-dash serve BATCH [--port N] [--label NAME=TEXT]... [--no-browser]
  fleet-dash snapshot BATCH -o DIR [--label ...] [--title T] [--caption C] [--no-anonymize] [--force]
  fleet-dash snapshot --from-json SAVED.json -o DIR [...]    a fleet-timeline --save-json file; offline
  fleet-dash snapshot --demo -o DIR [...]                    invented data (the browser check uses it)
  fleet-dash demo [--port N] [--no-browser]                  the live page on invented data

serve and snapshot BATCH read FLEET_VIEWER_TOKEN, FLEET_BROKER_URL and FLEET_ALLOW_HTTP exactly like
fleet-progress. The token stays in this process; the browser sees only the trimmed view (dash/view.py).
A snapshot is DIR/index.html, one self-contained file, workers anonymized unless labelled.
Exit codes: 0 fine, 1 the broker said no, 2 bad usage, configuration or file.
"""

import argparse
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .. import progress, timeline
from . import demo, page, view
from .poller import Poller
from .server import HOST, create_app


def _bind(port: int) -> socket.socket:
    """Bind 127.0.0.1:port now (0 = any free port) and keep the socket, so a busy or invalid port
    fails before any address is printed and no other program can take a port we only looked up."""
    sock = socket.socket()
    try:
        sock.bind((HOST, port))
    except BaseException:
        sock.close()
        raise
    return sock


def inside_repo(path: Path) -> bool:
    """True if `path` (existing or not) is in a git working tree: a .git (folder, or file in a
    worktree) in it or any folder above it."""
    resolved = path.resolve()
    return any((d / ".git").exists() for d in (resolved, *resolved.parents))


def _serve(
    app, poller: Poller, sock: socket.socket, url: str, open_browser: bool
) -> None:  # replaced in tests
    import uvicorn

    stop = threading.Event()
    # daemon: a fetch in flight (bounded by progress.fetch's 10 s timeout) never holds up exit
    threading.Thread(
        target=poller.run_forever, args=(stop,), daemon=True, name="fleet-dash-poll"
    ).start()
    if open_browser:
        webbrowser.open(url)
    try:
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])
    finally:
        stop.set()


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fleet-dash", description="A batch as a live page or a snapshot."
    )
    sub = p.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="watch a batch live in the browser")
    serve.add_argument("batch")
    snap = sub.add_parser("snapshot", help="write one self-contained HTML file")
    snap.add_argument("batch", nargs="?")
    snap.add_argument("--from-json", metavar="PATH", help="a fleet-timeline --save-json file")
    snap.add_argument("--demo", action="store_true", help="invented data")
    snap.add_argument("-o", "--output", required=True, metavar="DIR", help="writes DIR/index.html")
    snap.add_argument("--title", help="the heading (default: the batch name)")
    snap.add_argument("--caption", help="a line under the heading")
    snap.add_argument("--no-anonymize", action="store_true", help="keep raw worker names")
    snap.add_argument(
        "--force", action="store_true", help="overwrite index.html; allow a folder in a git tree"
    )
    show = sub.add_parser("demo", help="the live page on invented data")
    for sp in (serve, show):
        sp.add_argument("--port", type=int, default=0, help="default: a free port")
        sp.add_argument("--no-browser", action="store_true")
    for sp in (serve, snap):
        sp.add_argument(
            "--label",
            action="append",
            default=[],
            metavar="NAME=TEXT",
            help="a worker's shown name",
        )
    return p


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # argparse: 2 for a usage error, 0 for --help
        return e.code if isinstance(e.code, int) else 2

    def fail(message: str, code: int = 2) -> int:
        print(f"fleet-dash: {message}", file=sys.stderr)
        return code

    try:
        labels = timeline.parse_labels(getattr(args, "label", []))
    except ValueError as e:
        return fail(str(e))
    batch = getattr(args, "batch", None)
    if batch is not None and not progress.BATCH.fullmatch(batch):
        return fail("a batch is lowercase letters, digits and '-', at most 63 characters")
    if args.command == "snapshot":
        return _snapshot(args, env, labels, fail)
    if args.command == "demo":
        poller = Poller(demo.BATCH, demo.fetcher(time.time() - 0.6 * demo.END))
        print("fleet-dash: demo data (invented workers and scenes)")
    else:
        try:
            base_url, token, allow_http = progress.viewer_config(env)
        except ValueError as e:  # messages here never contain the token
            return fail(str(e))
        poller = Poller(batch, lambda path: progress.fetch(base_url, token, path, allow_http))
    try:
        sock = _bind(args.port)
    except (OSError, OverflowError):
        return fail(f"port {args.port} is in use or invalid")
    try:
        poller.poll_once()
        error = poller.latest()[3]
        if error:
            print(
                f"fleet-dash: first poll: {error.replace('_', ' ')}; the page keeps trying",
                file=sys.stderr,
            )
    except BaseException:
        sock.close()
        raise
    try:
        port = sock.getsockname()[1]
        key = secrets.token_urlsafe(32)
        url = f"http://{HOST}:{port}/?t={key}"
        print(
            f"fleet-dash: {url}\n(Ctrl+C stops it; the address works only for this run)",
            flush=True,
        )
        _serve(create_app(poller, key, port, labels=labels), poller, sock, url, not args.no_browser)
    finally:
        sock.close()
    return 0


def _snapshot(args, env: dict[str, str], labels: dict[str, str], fail) -> int:
    if sum(bool(s) for s in (args.batch, args.from_json, args.demo)) != 1:
        return fail("give one of: a batch, --from-json PATH, --demo")
    out = Path(args.output)
    index = out / "index.html"
    if not args.force:
        if inside_repo(out):
            return fail(
                f"{out} is inside a git working tree; write snapshots outside the repository"
                " (or pass --force)"
            )
        if index.exists():
            return fail(f"{index} exists; pass --force to overwrite it")
    detail = None
    try:
        if args.demo:
            detail, tl, now = demo.finished_batch()
        elif args.from_json:
            tl = timeline._load(args.from_json)
            drawn = tl.get("drawn_at")
            now = drawn if timeline._num(drawn) else timeline._latest_event(tl)
        else:
            base_url, token, allow_http = progress.viewer_config(env)
            answers = []
            for path in (f"/batches/{args.batch}", f"/batches/{args.batch}/timeline"):
                status, body = progress.fetch(base_url, token, path, allow_http)
                if status == 404:
                    return fail(
                        "no such batch (or none of its jobs is within this token's clearance): "
                        f"{args.batch}",
                        1,
                    )
                if status != 200 or not isinstance(body, dict):
                    return fail(f"the broker answered {status or 'nothing'}", 1)
                answers.append(body)
            detail, tl = answers
            jobs = tl.get("jobs")
            if not (isinstance(jobs, list) and all(isinstance(j, dict) for j in jobs)):
                return fail("the broker's answer is not a batch with a list of jobs", 1)
            as_of = detail.get("as_of") if isinstance(detail, dict) else None
            now = as_of if timeline._num(as_of) else time.time()  # the broker's clock, not the PC's
        v = view.trim(
            detail, tl, now, labels=labels, anonymize=not args.no_anonymize, live=False,
            title=args.title, caption=args.caption,
        )  # fmt: skip
        out.mkdir(parents=True, exist_ok=True)
        timeline._write(str(index), page.snapshot_page(v), args.force)
        index.chmod(0o644)  # mkstemp made it 0600; a snapshot is meant to be published
    except (ValueError, OSError) as e:  # messages here never contain the token
        return fail(str(e))
    print(f"fleet-dash: wrote {index}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
