"""fleet-review serve | import-manifests | export (ADR 0046) | demo (ADR 0047)."""

import argparse
import os
import secrets
import socket
import sys
import tempfile
import webbrowser
from pathlib import Path

from . import names
from .backup import BackupError, after_export
from .backup import stage as stage_backup
from .demo import DemoError
from .demo import build as build_demo
from .export import MOD, export
from .migrate import MigrateError, migrate_scene
from .security import check_bind, inside
from .sources import SourceError, import_manifests, load_scenes
from .store import Store

HOST = "127.0.0.1"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fleet-review")
    sub = p.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="run the review app on 127.0.0.1")
    serve.add_argument("--data", type=Path, required=True)
    serve.add_argument("--port", type=int, default=0)
    serve.add_argument("--no-browser", action="store_true")
    serve.add_argument(
        "--table",
        type=Path,
        help="the script-table folder fleet-segment reads (optional: the chapter view shows the script line)",
    )
    serve.add_argument(
        "--cues",
        type=Path,
        help="a local folder of the mod's cue sounds for the listening room (optional; never committed)",
    )
    imp = sub.add_parser("import-manifests", help="borders.json from cut-scene manifests")
    imp.add_argument("--data", type=Path, required=True)
    imp.add_argument("--chapter", required=True)
    imp.add_argument("--source", required=True, help="the source video's file name inside --data")
    imp.add_argument(
        "--confirmed", action="store_true", help="record each border as confirmed by eye"
    )
    exp = sub.add_parser("export", help="write the effective state for the pipeline")
    exp.add_argument("--data", type=Path, required=True)
    stg = sub.add_parser(
        "backup-stage",
        help="copy the irreplaceable small files (and a snapshot of the log) for restic",
    )
    stg.add_argument("--data", type=Path, required=True)
    stg.add_argument(
        "--out", type=Path, required=True, help="emptied on each run; use a folder only this makes"
    )
    mig = sub.add_parser(
        "migrate-drafts",
        help="convert the room's v1 hand drafts to pass2-v2 (keeps pass2-draft.v1.json; safe to run twice)",
    )
    mig.add_argument("--data", type=Path, required=True)
    nm = sub.add_parser(
        "names-migrate",
        help="make a chapter's hand-written names.json the game-wide names record (once)",
    )
    nm.add_argument("--data", type=Path, required=True)
    nm.add_argument("--chapter", required=True)
    nm.add_argument("--table", type=Path, required=True)
    demo = sub.add_parser("demo", help="serve made-up data (a test pattern) for screenshots")
    demo.add_argument(
        "--data", type=Path, default=Path(tempfile.gettempdir()) / "fleet-review-demo"
    )
    demo.add_argument("--port", type=int, default=0)
    demo.add_argument("--no-browser", action="store_true")
    a = p.parse_args(argv)

    if a.cmd == "demo":
        try:
            build_demo(a.data)
        except DemoError as e:
            print(e, file=sys.stderr)
            return 2
        print(f"demo data in {a.data} (made up: a test pattern, invented scenes)")
    elif not a.data.is_dir():
        print(f"no data folder: {a.data}", file=sys.stderr)
        return 2
    table = (
        a.data / "table" if a.cmd == "demo" else getattr(a, "table", None)
    )  # the demo's invented table
    if table is not None and not table.is_dir():
        print(f"no table folder: {table}", file=sys.stderr)
        return 2
    if a.cmd == "backup-stage":  # before the Store is opened: a backup must not create the log
        try:
            staged = stage_backup(a.data, a.out)
        except BackupError as e:
            print(f"fleet-review: backup-stage: {e}", file=sys.stderr)
            return 2
        print(f"staged {len(staged)} file(s) in {a.out}")
        return 0
    if a.cmd == "migrate-drafts":  # file work only: no Store, so no log is created
        failed = 0
        for s in load_scenes(a.data):
            try:
                result = migrate_scene(inside(a.data, a.data / s.scene))
            except (MigrateError, PermissionError) as e:
                print(f"fleet-review: migrate-drafts: {e}", file=sys.stderr)
                failed += 1
                continue
            if result != "no draft":
                print(f"{s.scene}: {result}")
        if failed:
            print(f"{failed} scene(s) skipped; fix them and run again", file=sys.stderr)
        return 1 if failed else 0
    cues = getattr(a, "cues", None)
    if cues is not None and not cues.is_dir():
        print(f"no cue folder: {cues}", file=sys.stderr)
        return 2
    store = Store(a.data / "review" / "corrections.db")
    if a.cmd == "names-migrate":
        try:
            print(names.migrate_chapter(a.data, store, a.chapter, table))
        except (names.RecordError, SourceError) as e:
            print(f"fleet-review: names-migrate: {e}", file=sys.stderr)
            return 1
        return 0
    if a.cmd == "import-manifests":
        out = import_manifests(a.data, a.chapter, a.source, store if a.confirmed else None)
        print(f"wrote {out}")
        return 0
    if a.cmd == "export":
        paths = export(a.data, store)
        print(f"wrote {len(paths)} file(s)")
        for path in paths:
            print(f"  {path}")
        chapters = sum(1 for path in paths if path.name == "borders.confirmed.json")
        for_mod = [p for p in paths if p.relative_to(a.data).parts[1:2] == (MOD,)]
        scene_cards = sum(1 for p in paths if p.name == "scene-card.json") - len(for_mod)
        print(
            f"{chapters} chapter border file(s), {len(paths) - chapters - scene_cards - len(for_mod)} card file(s)"
        )
        if scene_cards:
            print(f"{scene_cards} scene card(s) (scene-card-v2)")
        for folder in sorted({p.parent.parent for p in for_mod}):
            print(f"for the mod, copy over its data/{MOD} folder (delete that one first): {folder}")
        after_export(
            a.data, os.environ
        )  # only when FLEET_REVIEW_BACKUP_SCRIPT is set; warns, never fails
        return 0

    import uvicorn

    from . import app as app_module
    from .media import Media
    from .runner import Runner

    check_bind(HOST)
    media = Media(a.data)
    # Chapter proxies (ADR 0056): built one at a time while the app runs; previews use them once they exist.
    media.clean_stale_tmp()  # half-written cuts a killed run left behind
    try:
        jobs = app_module.proxy_jobs(a.data, store)
    except SourceError as e:  # the app still starts and shows its "pipeline file problem" page
        print(f"fleet-review: no proxies built, pipeline file problem: {e}", file=sys.stderr)
        jobs = []
    media.build_proxies_in_background(
        jobs,
        on_error=lambda e: print(f"fleet-review: proxy build failed: {e}", file=sys.stderr),
    )
    port = a.port or _free_port()
    token = secrets.token_urlsafe(32)
    url = f"http://{HOST}:{port}/?t={token}"
    print(f"fleet-review: {url}\n(Ctrl+C stops it; the address works only for this run)")
    if not a.no_browser:
        webbrowser.open(url)
    # serve runs jobs from the scene page (ADR 0069); the demo's made-up data never runs one (ruling C10)
    runner = None if a.cmd == "demo" else Runner(a.data.resolve())
    app = app_module.create_app(
        a.data,
        token,
        port,
        store=store,
        media=media,
        table=table,
        cues=cues,
        runner=runner,
        styleguide=a.cmd == "demo",  # the inventory is demo-only (ADR 0091)
    )
    uvicorn.run(
        app,
        host=HOST,
        port=port,
        log_level="warning",
        # Not asyncio's default on Windows: that loop closes the listening socket for good when a browser drops a
        # connection while it is being accepted, so the app runs on and nothing can reach it. Nothing here needs
        # what only that loop has (asyncio subprocesses; jobs run in threads).
        loop="asyncio:SelectorEventLoop",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
