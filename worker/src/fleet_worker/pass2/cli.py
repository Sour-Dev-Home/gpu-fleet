"""fleet-pass2: pass 2 v2 on the maintainer's backends (ADR 0067). Subcommands:
  spike check-bundle FILE...            a hand-built bundle against schemas/pass2-bundle-v2.json
  spike run --bundles DIR --out DIR --model NAME [--ollama-url URL]
  spike seal --runs DIR --bundles DIR --models SMALL LARGE --out DIR
  spike tally --key FILE --scores FILE --incumbent NAME
  bible --data DIR --chapter ID --table DIR [--model NAME] [--ollama-url URL] [--placed | --replace] ...
  bible --data DIR --chapter ID --table DIR --evt-dir DIR --seen   (no model: bible.seen.json beside the draft)
      --movies: also asks Claude Code who is on screen in each movie scene (ADR 0112); sends looks and shot descriptions
  run --data DIR --chapter ID --table DIR [--scene ID ...] [--writer sonnet|local] [--out DIR]
      sonnet (default): Claude Code on the maintainer's subscription (ADR 0106); local: the model pass2/models.lock pins
  bible-score --draft FILE --gold FILE [--json]
  reference freeze --data DIR --chapter ID --scene ID ...   (ADR 0134: copy hand-made pass2.json into a new reference version)
Frames and derived text go only to the --ollama-url given (a loopback or private-network host unless
--allow-remote-model), except that `run --writer sonnet` sends a scene's derived text to Anthropic (ADR 0106); never print model text to the console or a log."""

import argparse
import csv
import hashlib
import ipaddress
import json
import os
import random
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..loop import JobFailed
from ..ollama import ModelServerUnavailable, check_models, validate_doc
from ..packaged import load_model_lock, load_schema
from ..progress import progress
from . import bible, config, evt, llm, speaker_bible, spike
from . import frames as frames_mod

REFERENCE_REFUSED = (
    "fleet-pass2: --reference is refused: the bible reads game data only, never an external plot reference "
    "(ADR 0067, 'Game data only', maintainer 2026-12-04)"
)


_PRIVATE_V4 = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)  # RFC 1918
REMOTE_MODEL_REFUSED = (
    "--ollama-url {host}: not a loopback or private-network host. Frames and derived text would leave the "
    "maintainer's machines; add --allow-remote-model only for a backend that is the maintainer's own"
)


def local_model_host(url: str) -> bool:
    """True for a host on the maintainer's machines or LAN (final review M12): localhost, a .local name, a loopback
    or link-local address, or an RFC 1918 one. Any other name could resolve anywhere, so it is not."""
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local:
        return True
    return isinstance(ip, ipaddress.IPv4Address) and any(ip in n for n in _PRIVATE_V4)


def _client(url: str, limit: float = 900.0) -> httpx.Client:
    """limit (seconds) is both the per-call time limit (llm.ask) and the read timeout here."""
    return httpx.Client(base_url=url, timeout=httpx.Timeout(10.0, read=limit))


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _tag(model: str) -> str:
    """The folder a model's runs live in: its name with the tag colon made filesystem-safe."""
    return model.replace(":", "_")


def _check_bundle(a) -> int:
    bad = 0
    for f in a.files:
        problems = validate_doc(_read(Path(f)), load_schema("pass2-bundle-v2"))
        for p in problems:
            print(f"{Path(f).name}: {p}")
        bad += bool(problems)
    return 1 if bad else 0


def _answer(
    client, model: str, version: str, payload: dict, limit: float = 900.0
) -> tuple[dict, dict]:
    """One answer with one repair; returns (answer or {}, record of codes and numbers, never text)."""
    schema = load_schema(version)
    rec = {
        "seconds": 0.0,
        "prompt_tokens": None,
        "schema_problems_first": 0,
        "schema_problems_after": None,
    }
    reply = llm.ask(client, model, version, payload, limit=limit)
    rec["seconds"] += reply.seconds
    rec["prompt_tokens"] = reply.prompt_tokens
    try:
        doc = json.loads(reply.text)
        problems = validate_doc(doc, schema)
    except ValueError:
        doc, problems = None, ["$: not valid JSON"]
    rec["schema_problems_first"] = len(problems)
    if problems:
        reply = llm.ask(
            client,
            model,
            version,
            payload,
            note="your previous output was invalid: " + "; ".join(problems[:5]),
            limit=limit,
        )
        rec["seconds"] += reply.seconds
        try:
            doc = json.loads(reply.text)
            problems = validate_doc(doc, schema)
        except ValueError:
            doc, problems = None, ["$: not valid JSON"]
        rec["schema_problems_after"] = len(problems)
    return (doc if not problems else {}), rec


def _spike_run(a) -> int:
    client = _client(a.ollama_url, a.limit)
    digest = llm.served_digest(client, a.model)
    cfg = config.defaults()
    cps = config.speech_cps(None, cfg)
    for f in sorted(Path(a.bundles).glob("*.bundle.json")):
        scene = f.name.removesuffix(".bundle.json")
        bundle = _read(f)
        problems = validate_doc(bundle, load_schema("pass2-bundle-v2"))
        if problems:  # never send a malformed bundle to a model
            print(f"{scene}: skipped, invalid bundle ({'; '.join(problems[:5])})")
            continue
        try:
            answer, rec = _answer(client, a.model, "pass2-v2", bundle, a.limit)
        except JobFailed as e:
            print(f"{scene}: failed ({e.reason}: {e.detail})")
            continue
        rec.update(llm.loaded_vram(client, a.model))
        rec["code_metrics"] = spike.code_metrics(bundle, answer, cfg, cps)
        _write(
            Path(a.out) / _tag(a.model) / f"{scene}.json",
            {
                "model": a.model,
                "model_digest": digest,
                "scene": scene,
                "answer": answer,
                "record": rec,
            },
        )
        print(
            f"{scene}: {rec['seconds']:.1f} s, schema problems {rec['schema_problems_first']} then "
            f"{rec['schema_problems_after']}"
        )
    return 0


def _clips(data: Path, scene: str, out: Path) -> dict[int, str]:
    """shot -> its first piece's clip, relative to the sheet (manifest.tsv, ADR 0052), so file:// can play it."""
    path = data / scene / "manifest.tsv"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        rows = sorted(
            csv.DictReader(f, delimiter="\t"), key=lambda r: (int(r["shot"]), int(r["piece"]))
        )
    found: dict[int, str] = {}
    for r in rows:
        clip = data / scene / r["file"]
        try:
            ref = os.path.relpath(clip, out).replace(os.sep, "/")
        except ValueError:  # another Windows drive: no relative path exists
            ref = clip.resolve().as_uri()
        found.setdefault(int(r["shot"]), ref)
    return found


def _spike_seal(a) -> int:
    small, large = a.models
    tag = {m: _tag(m) for m in (small, large)}
    bundles = {}
    for f in sorted(Path(a.bundles).glob("*.bundle.json")):
        scene = f.name.removesuffix(".bundle.json")
        missing = [
            m for m in (small, large) if not (Path(a.runs) / tag[m] / f"{scene}.json").is_file()
        ]
        if missing:  # a scene one model timed out on cannot be compared: leave it out, loudly
            print(f"{scene}: skipped, no run file for {', '.join(missing)}")
            continue
        bundles[scene] = _read(f)
    key = spike.seal(list(bundles), (small, large), random.Random(secrets.randbits(64)))
    answers = {s: {side: _read(Path(a.runs) / tag[m] / f"{s}.json")["answer"] for side, m in key[s].items()}
               for s in bundles}  # fmt: skip
    clips = {s: _clips(a.data, s, Path(a.out)) if a.data else {} for s in bundles}
    # The key never goes in the sheet folder: it is the one file that unblinds the sheet.
    key_path = a.key if a.key is not None else Path(a.out).parent / "key" / "spike-key.json"
    _write(key_path, key)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "sheet.html").write_text(
        spike.render_sheet(bundles, answers, clips), encoding="utf-8"
    )
    print(f"sealed {len(key)} scene(s); do not open {key_path} until scores.json is saved")
    return 0


def _spike_tally(a) -> int:
    expected = {
        f.name.removesuffix(".bundle.json"): [e["id"] for e in _read(f)["entries"]]
        for f in Path(a.bundles).glob("*.bundle.json")
    }
    totals = spike.tally(_read(Path(a.key)), _read(Path(a.scores)), expected)
    d = spike.decide(totals, a.incumbent)
    for t in totals.values():
        print(f"{t.model}: {t.entries} entries, {t.wrong} wrong, score {t.score}")
    print(f"winner: {d.winner} ({d.why})")
    return 0


def _model_url_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434",
        help="the model server; a loopback or private-network host (localhost, *.local, RFC 1918, link-local) "
        "unless --allow-remote-model",
    )
    p.add_argument(
        "--allow-remote-model",
        action="store_true",
        help="allow any --ollama-url host: frames and derived text then leave the maintainer's machines",
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fleet-pass2")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("spike").add_subparsers(dest="spike", required=True)
    c = sp.add_parser("check-bundle")
    c.add_argument("files", nargs="+")
    r = sp.add_parser("run")
    r.add_argument("--bundles", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--model", required=True)
    _model_url_args(r)
    r.add_argument(
        "--limit",
        type=float,
        default=900.0,
        help="seconds a model call may take; also the HTTP read timeout",
    )
    s = sp.add_parser("seal")
    s.add_argument(
        "--key",
        type=Path,
        default=None,
        help="where the A/B key is written (default: key/spike-key.json beside the sheet folder, never in it)",
    )
    s.add_argument("--runs", required=True)
    s.add_argument("--bundles", required=True)
    s.add_argument("--models", nargs=2, required=True, metavar=("INCUMBENT", "CHALLENGER"))
    s.add_argument("--out", required=True)
    s.add_argument(
        "--data",
        type=Path,
        default=None,
        help="footage folder: puts each shot's clip beside its entry",
    )
    t = sp.add_parser("tally")
    t.add_argument("--key", required=True)
    t.add_argument("--scores", required=True)
    t.add_argument(
        "--bundles", required=True, help="the bundles folder: every entry must be scored"
    )
    t.add_argument("--incumbent", required=True)
    b = sub.add_parser("bible")
    b.add_argument("--data", required=True, type=Path)
    b.add_argument("--chapter", required=True)
    b.add_argument("--table", required=True, type=Path)
    b.add_argument(
        "--model", default=None, help="default: the model pass2/models.lock pins (ADR 0068)"
    )
    _model_url_args(b)
    b.add_argument(
        "--lore",
        type=Path,
        default=None,
        help="the game-derived glossary (JSON, kept on D:, never committed); absent means no glossary (ADR 0076)",
    )
    b.add_argument(
        "--evt-dir",
        type=Path,
        default=None,
        help="a folder of extracted .EVT files (searched recursively); absent means no staging hints (ADR 0076)",
    )
    b.add_argument(
        "--frames",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="on (default): frames from the chapter's source video (borders.json 'source') go to a vision model. "
        "Speakers --evt-dir locates get a crop (bible-sf6); with no --evt-dir every speaker becomes a 'place me' "
        "card and nothing is asked (ADR 0080), unless --pick. --no-frames runs the text-only bible-sf4 (ADR 0074)",
    )
    b.add_argument(
        "--placed",
        action="store_true",
        help="describe only the speakers the reviewer placed by click (bible.places.json), with the bible-sf6 "
        "describe path; writes bible.placed.json and never rewrites bible.draft.json (ADR 0080)",
    )
    b.add_argument(
        "--seen",
        action="store_true",
        help="no model call: write the ADR 0097 seen suggestions for the existing bible.draft.json's entities to "
        "bible.seen.json (keyed by the draft's sha256), so a reviewed draft gets them without a new draft; needs "
        "--evt-dir and never rewrites bible.draft.json (ADR 0097 amendment)",
    )
    b.add_argument(
        "--movies",
        action="store_true",
        help="with --seen: one Claude Code call per movie scene matches the cast's looks with the shot descriptions "
        "(ADR 0112); what is already answered is not asked again. Without --evt-dir the file's in-engine "
        "suggestions stay as they are",
    )
    b.add_argument(
        "--pick",
        action="store_true",
        help="keep the old bible-sf5 whole-frame pick for speakers code cannot locate, instead of leaving a "
        "'place me' card (ADR 0080 retired it as the default)",
    )
    b.add_argument(
        "--replace",
        action="store_true",
        help="write a new bible.draft.json over an existing one; the old draft is kept as "
        "bible.draft.<first 12 hex of its sha256>.json. Without it, a run refuses when a draft is there: the "
        "review's edits, merges, shot adds and clicks belong to the old draft and leave the page with it",
    )
    b.add_argument(
        "--reference",
        type=Path,
        default=None,
        help="refused: the bible reads game data only (ADR 0067)",
    )
    r2 = sub.add_parser(
        "run", help="write <scene>/pass2.json per scene with the pinned model (ADR 0067, 0068)"
    )
    r2.add_argument("--data", required=True, type=Path)
    r2.add_argument("--chapter", required=True)
    r2.add_argument("--table", required=True, type=Path)
    r2.add_argument("--scene", action="append", default=[], help="only this scene (repeatable)")
    r2.add_argument(
        "--writer",
        choices=("sonnet", "local"),
        default="sonnet",
        help="sonnet (default): one Claude Code call per scene on the subscription; the shot descriptions and bible "
        "text leave the maintainer's machines for Anthropic (ADR 0106). local: the pinned Ollama model",
    )
    r2.add_argument(
        "--out",
        type=Path,
        default=None,
        help="write <scene>/pass2.json and the run log under this folder instead of --data, to try a run",
    )
    _model_url_args(r2)
    tm = sub.add_parser(
        "timing",
        help="place each movie cue when what its brief names is on screen (ADR 0145); sends frames, cue texts and looks",
    )
    tm.add_argument("--data", required=True, type=Path)
    tm.add_argument("--chapter", required=True)
    tm.add_argument("--table", required=True, type=Path)
    tm.add_argument("--scene", action="append", default=[], help="only this scene (repeatable)")
    tm.add_argument(
        "--report",
        action="store_true",
        help="write no file and ask for no rewording; only print ids, outcomes and times",
    )
    ck = sub.add_parser(
        "check",
        help="judge each movie cue of the exported card against its frames (ADR 0146); sends frames, cue texts and looks",
    )
    ck.add_argument("--data", required=True, type=Path)
    ck.add_argument("--chapter")
    ck.add_argument("--table", type=Path)
    ck.add_argument("--scene", action="append", default=[], help="only this scene (repeatable)")
    ck.add_argument(
        "--accept",
        metavar="SCENE:CUE",
        help="accept a cue that failed, as it is now (no model call); --chapter and --table are not needed",
    )
    s = sub.add_parser(
        "bible-score", help="score a bible draft against a confirmed bible.json (ADR 0073)"
    )
    s.add_argument("--draft", required=True, type=Path)
    s.add_argument("--gold", required=True, type=Path, help="the maintainer's confirmed bible.json")
    s.add_argument("--json", action="store_true", help="print the full result as JSON")
    ref = sub.add_parser(
        "reference", help="the reference set and its scorer (ADR 0134)"
    ).add_subparsers(dest="reference", required=True)
    rf = ref.add_parser(
        "freeze", help="copy approved (hand-made) pass2.json files into a new reference version"
    )
    rf.add_argument("--data", required=True, type=Path)
    rf.add_argument("--chapter", required=True)
    rf.add_argument(
        "--scene", action="append", required=True, help="a scene id such as ch1-s001 (repeatable)"
    )
    sc = ref.add_parser("score", help="judge a draft run against the latest reference version")
    sc.add_argument("--data", required=True, type=Path)
    sc.add_argument("--chapter", required=True)
    sc.add_argument("--draft", required=True, type=Path, help="folder of <scene>/pass2.json drafts")
    sp = ref.add_parser(
        "spot",
        help="answer the latest run's spot checks; prints scene text: run it yourself, never through an agent",
    )
    sp.add_argument("--data", required=True, type=Path)
    sp.add_argument("--chapter", required=True)
    g = ref.add_parser(
        "gate", help="exit 0 only when the latest run passed and the judge is trusted"
    )
    g.add_argument("--data", required=True, type=Path)
    g.add_argument("--chapter", required=True)
    return p


def _spot(a, reference, refscore) -> int:
    run = refscore.latest_run(a.data, a.chapter)
    if run is None:
        print("reference: no score run", file=sys.stderr)
        return 1
    todo = [(i, s) for i, s in enumerate(run.get("spot", [])) if refscore.spot_open(s)]
    draft = Path(run["draft"]) if isinstance(run.get("draft"), str) else None
    claims = sorted({s["scene"] for _, s in todo if s["kind"] == "claims"})
    if claims and draft is None:
        print("reference: no_draft_folder", file=sys.stderr)
        return 1
    for sid in claims:  # show the draft that was scored, never a newer one
        try:
            raw = (draft / sid / "pass2.json").read_bytes()
        except OSError:
            raw = b""
        want = (run.get("scenes", {}).get(sid) or {}).get("draft_sha256")
        if hashlib.sha256(raw).hexdigest() != want:
            print(f"reference: draft_changed:{sid}", file=sys.stderr)
            return 1
    refs = reference.load(a.data, a.chapter, run.get("reference"))

    def cue(doc: dict | None, cid: str) -> dict:
        return next((e for e in (doc or {}).get("entries", []) if e.get("id") == cid), {})

    for i, s in todo:
        print(f"{s['scene']} {s['kind']} {s['id']} judge: {s['verdict']}")
        r = cue(refs.get(s["scene"]), s["id"])
        print(f"  reference brief: {r.get('brief')}\n  reference full: {r.get('full')}")
        if s["kind"] == "claims":
            d = cue(refscore._read(draft / s["scene"] / "pass2.json"), s["id"])
            print(f"  draft brief: {d.get('brief')}\n  draft full: {d.get('full')}")
        while (ans := input("Agree with the judge? [y/n] ").strip().lower()) not in ("y", "n"):
            pass
        right = None
        if ans == "n":  # ADR 0144: which verdict is right; its first letter is enough
            others = [v for v in refscore.VERDICTS[s["kind"]] if v != s["verdict"]]
            while right is None:
                said = input(f"Right verdict? [{'/'.join(others)}] ").strip().lower()
                right = next((v for v in others if said in (v, v[0])), None)
        refscore.answer_spot(a.data, a.chapter, run["run"], i, ans == "y", right)
    print(f"reference: {len(todo)} spot checks answered")
    for sid, s in refscore.corrected(refscore.latest_run(a.data, a.chapter)).items():
        print(
            f"{sid} with your verdicts: false={s['false']} unneeded={s['unneeded']} "
            f"{'pass' if s['passed'] else 'FAIL'}"
        )
    print(f"reference gate: {refscore.gate(a.data, a.chapter)[1]}")
    return 0


def _reference(a) -> int:
    from datetime import UTC, datetime

    from . import claude_writer, reference, refscore
    from .config import load_config, read_rate, speech_cps

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        if a.reference == "freeze":
            print(
                f"reference: froze {reference.freeze(a.data, a.chapter, a.scene, now)} ({len(a.scene)} scenes)"
            )
            return 0
        if a.reference == "score":
            cfg = load_config(a.data)
            r = refscore.score_run(
                a.data,
                a.chapter,
                a.draft,
                now,
                speech_cps(read_rate(a.data), cfg),
                cfg["gap_margin"],
                n=int(cfg["script_run_words"]),
            )
            for sid, s in r["scenes"].items():
                print(
                    f"{sid} {s['status']} coverage={s['coverage']} false={s['false']} fit={s['fit']} "
                    f"concise={s['concise']} timely={s['timely']} unneeded={s['unneeded']} "
                    f"{'pass' if s['passed'] else 'FAIL'}"
                )
            print(
                f"run {r['run']}: {'passed' if r['passed'] else 'not passed'}; "
                f"{len(r['spot'])} spot checks to answer"
            )
            return 0
        if a.reference == "gate":
            ok, why = refscore.gate(a.data, a.chapter)
            print(f"reference gate: {why}")
            return 0 if ok else 1
        if a.reference == "spot":
            return _spot(a, reference, refscore)
    except reference.RefError as e:
        print(f"reference: {e}", file=sys.stderr)
        return 1
    except claude_writer.Limit:
        print("reference: usage limit", file=sys.stderr)
        return 3
    except JobFailed as e:  # the reason code only, never the detail
        print(f"reference: {e.reason}", file=sys.stderr)
        return 1
    return 2


def _bible_score(a) -> int:
    from . import score

    docs = []
    for path in (a.draft, a.gold):
        try:
            docs.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            print(f"bible-score: {path.name}: {type(e).__name__}", file=sys.stderr)
            return 1
    r = score.score(*docs)
    print(json.dumps(r, indent=1) if a.json else score.report(r))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = _parser()
    a = p.parse_args(argv)
    url = getattr(a, "ollama_url", None)
    if url is not None and not a.allow_remote_model and not local_model_host(url):
        p.error(REMOTE_MODEL_REFUSED.format(host=urlsplit(url).hostname or url))
    if a.cmd == "bible" and a.placed and (not a.frames or a.pick):
        p.error(
            "--placed describes from frames with the bible-sf6 path; it cannot go with --no-frames or --pick"
        )
    if a.cmd == "bible" and a.movies and not a.seen:
        p.error("--movies goes with --seen")
    if a.cmd == "bible" and a.seen:
        if a.placed or a.replace or a.pick or not a.frames:
            p.error(
                "--seen cannot go with --placed, --replace, --pick or --no-frames: it only reads the existing draft"
            )
        if a.evt_dir is None and not a.movies:
            p.error("--seen needs --evt-dir: the suggestions come from the event data (ADR 0097)")
    if a.cmd == "spike":
        try:
            return {"check-bundle": _check_bundle, "run": _spike_run, "seal": _spike_seal,
                    "tally": _spike_tally}[a.spike](a)  # fmt: skip
        except spike.RubricError as e:
            print(f"fleet-pass2: {e}", file=sys.stderr)
            return 1
    if a.cmd == "timing":
        return _timing(a)
    if a.cmd == "check":
        return _check(a)
    if a.cmd == "bible-score":
        return _bible_score(a)
    if a.cmd == "reference":
        return _reference(a)
    if a.cmd == "run":
        if (
            not a.scene
        ):  # a whole-chapter run, with or without --out, waits for the reference gate (ADR 0134)
            from . import refscore

            # a local draft, and so its score run, records the locked model's name
            writer = _lock_model()[0] if a.writer == "local" else a.writer
            ok, why = refscore.gate(a.data, a.chapter, writer=writer)
            if not ok:
                print(f"reference gate: {why}", file=sys.stderr)
                return 1
        return _run(a)
    if a.cmd == "bible" and a.seen:
        return _bible_seen(a)  # no local model, so no model lock read
    if a.cmd == "bible":
        if a.model is None:
            a.model = _lock_model()[0]
        if a.reference is not None:
            print(REFERENCE_REFUSED, file=sys.stderr)
            return 2
        return _bible(a)
    return 2


def _timing(a) -> int:
    """ADR 0145: place each movie cue when what its brief names is on screen. Ids, outcomes and times only."""
    import subprocess

    from . import timing
    from .bundle import ChapterError, load_chapter
    from .config import load_config

    try:
        ch = load_chapter(a.data, a.chapter, a.table)
    except ChapterError as e:
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    return timing.time_chapter(
        ch, a.data, load_config(a.data), a.scene, report=a.report, run=subprocess.run
    )


def _check(a) -> int:
    """ADR 0146: judge each movie cue of the exported card, or accept one that failed. Ids, verdicts and counts only."""
    import subprocess

    from . import cuecheck
    from .bundle import ChapterError, load_chapter
    from .config import load_config

    if a.accept:
        return cuecheck.accept(a.data, a.accept)
    if not (a.chapter and a.table):
        print("fleet-pass2 check: --chapter and --table are needed", file=sys.stderr)
        return 2
    try:
        ch = load_chapter(a.data, a.chapter, a.table)
    except ChapterError as e:
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    return cuecheck.check_chapter(ch, a.data, load_config(a.data), a.scene, run=subprocess.run)


def _lock_model() -> tuple[str, str]:
    ((name, digest),) = load_model_lock("pass2/models.lock").items()
    return name, digest


def _run(a) -> int:
    """fleet-pass2 run: one pass2.json per scene; console and log carry codes and numbers, never text."""
    from . import bundle as bundle_mod
    from . import claude_writer, window
    from . import run as runner
    from .bundle import ChapterError, Skip, build_scene, load_chapter
    from .config import load_config, read_rate, speech_cps

    sonnet = a.writer == "sonnet"
    if sonnet:
        model, digest = claude_writer.MODEL, claude_writer.DIGEST
    else:
        model, _ = _lock_model()
        client = _client(a.ollama_url)
        try:
            digest = check_models(client, load_model_lock("pass2/models.lock"))[model]
        except ModelServerUnavailable as e:  # refuses another build or a Thinking edition
            print(f"{a.chapter}: {e}", file=sys.stderr)
            return 1
    out_root = a.out or a.data
    try:
        ch = load_chapter(a.data, a.chapter, a.table)
    except ChapterError as e:
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    cfg = load_config(a.data)
    cps = speech_cps(read_rate(a.data), cfg)
    failed = 0
    seconds = [0.0]  # model time of the scene in flight
    ctx = [0]  # the largest num_ctx the scene in flight was asked with (ADR 0098)
    used = [
        0,
        "",
    ]  # Claude tokens of the scene in flight, and what the alias resolved to (ADR 0106)

    def ask_sonnet(bundle_doc: dict, note: str) -> dict | None:
        reply = claude_writer.ask(runner.PROMPT, bundle_doc, note)
        seconds[0] += reply.seconds
        used[0] += reply.tokens
        used[1] = reply.model
        return reply.answer

    def make_ask(version: str):
        def ask(bundle_doc: dict, note: str) -> dict | None:
            # a scene too big for any size is skipped or split before this; a repair note past the largest gets it
            size = bundle_mod.num_ctx_for(version, bundle_doc, note) or config.MAX_NUM_CTX
            ctx[0] = max(ctx[0], size)
            reply = llm.ask(client, model, version, bundle_doc, note=note, num_ctx=size)
            seconds[0] += reply.seconds
            try:
                return json.loads(reply.text)
            except ValueError:
                return None

        return ask

    names = [
        n for n in [s["scene"] for s in ch.scenes] + ch.leftovers if not a.scene or n in a.scene
    ]
    for number, name in enumerate(names):
        progress("pass2", number, len(names), name)
        seconds[0], ctx[0], used[0], used[1] = 0.0, 0, 0, ""
        version = runner.PROMPT
        path = out_root / name / "pass2.json"
        # --out without --scene: a run to try must not hold a model's version of a scene made by hand
        # in --data. Naming the scene with --scene drafts it into --out (ADR 0134 amends ADR 0100 for
        # that case only); a scene made by hand in --out itself, or in --data without --out, stays.
        named_trial = bool(a.out and a.scene)
        hand = next(
            (
                p
                for p in (path, *(() if named_trial else (a.data / name / "pass2.json",)))
                if runner.hand_made(p)
            ),
            None,
        )
        if name not in ch.leftovers and hand is not None:
            # ADR 0100: the scene editor's file stays; no bundle, no call, no cache check
            out = runner.hand_outcome(name, hand)
            print(f"{out.scene}: {out.status} {out.detail}")
        else:
            inp = (
                Skip(name, "a leftover scene (ADR 0090): pass 2 does not describe leftovers yet")
                if name in ch.leftovers
                else build_scene(ch, a.data, name, cfg, cps)
            )
            if isinstance(inp, Skip):
                print(f"{inp.scene}: skipped: {inp.reason}")
                out = runner.Outcome(inp.scene, "skipped", "", [])
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if sonnet:  # one call however big the scene is: no windows (ADR 0106)
                        inp = claude_writer.without_game_lines(inp, int(cfg["script_run_words"]))
                        out = runner.run_scene(
                            inp, ask_sonnet, model, digest, cfg, cps, path, offsite=True
                        )
                    elif bundle_mod.num_ctx_for(runner.PROMPT, inp.bundle) is None:
                        # ADR 0099: too big for one call, so it runs as windows
                        version = config.WINDOW_PROMPT
                        out = window.run_split(
                            inp, make_ask(version), model, digest, cfg, cps, path,
                            budget=config.WINDOW_BUDGET,
                        )  # fmt: skip
                    else:
                        out = runner.run_scene(
                            inp, make_ask(version), model, digest, cfg, cps, path
                        )
                except claude_writer.Limit:
                    out = runner.Outcome(
                        name, "stopped", "Claude usage limit; run again later to resume here", []
                    )
                except JobFailed as e:
                    out = runner.Outcome(name, "failed", f"model: {e.reason}", [])
                failed += out.status == "failed"
                print(f"{out.scene}: {out.status} {out.detail} ({seconds[0]:.0f} s)")
        gaps = runner.cue_gaps(path, cps) if out.status in ("written", "cached", "hand") else None
        log = out_root / "review" / "pass2-runs.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"chapter": a.chapter, "scene": out.scene, "model": model,
                                "prompt_version": version, "status": out.status,
                                "first_codes": out.first_codes, "seconds": round(seconds[0], 1),
                                "num_ctx": ctx[0] or None, "windows": out.windows,
                                "failed_call": out.failed_call, "entries_asked": out.entries_asked,
                                "entries_returned": out.entries_returned, "swapped": out.swapped,
                                "entries_missing_reasked": out.entries_missing_reasked,
                                "tokens": used[0] or None, "resolved_model": used[1] or None,
                                "cue_gaps": gaps}) + "\n")  # fmt: skip
        if out.status == "stopped":
            return 3
    progress("pass2", len(names), len(names))
    return 1 if failed else 0


def _asker(client, model: str, version: str):
    """The model call `speaker_bible` takes: JSON out ({} when the reply is not JSON), image cost on stderr."""

    def ask(
        payload: dict, note: str, images: list[bytes] | None = None, version: str = version
    ) -> dict:
        reply = llm.ask(client, model, version, payload, note=note, images=images)
        if images:  # numbers only, never text: what the images cost, to size num_ctx (ADR 0074)
            print(
                f"  {payload['speaker']}: {len(images)} images, prompt_tokens={reply.prompt_tokens}",
                file=sys.stderr,
            )
        try:
            return json.loads(reply.text)
        except ValueError:
            return {}

    return ask


def _sees_images(client, a, version: str) -> bool:
    """False (after saying why) when the model is known to have no vision capability; a note when it cannot be told."""
    caps = llm.capabilities(client, a.model)
    if caps is None:
        print(f"{a.chapter}: note: cannot tell whether {a.model} reads images", file=sys.stderr)
    elif "vision" not in caps:
        print(
            f"{a.chapter}: skipped: {a.model} has no vision capability, and {version} sends frames; "
            "use a vision model (qwen3-vl:8b-instruct) or --no-frames",
            file=sys.stderr,
        )
        return False
    return True


def _bible_placed(a) -> int:
    """ADR 0080: describe the speakers the reviewer placed. Reads bible.draft.json and bible.places.json, writes
    bible.placed.json and the answers' `via: placed`; never rewrites the draft."""
    import hashlib

    from .bundle import ChapterError, load_chapter
    from .config import load_config

    folder = a.data / a.chapter
    try:
        ch = load_chapter(a.data, a.chapter, a.table, need_bible=False)
        raw = (folder / "bible.draft.json").read_bytes()
        draft = json.loads(raw)
        places_doc = _read(folder / "bible.places.json")
        lore = speaker_bible.load_lore(a.lore) if a.lore is not None else None
    except (ChapterError, ValueError, OSError) as e:
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    sha = hashlib.sha256(raw).hexdigest()
    if not isinstance(places_doc, dict) or places_doc.get("draft_sha256") != sha:
        print(f"{a.chapter}: skipped: bible.places.json is for another draft", file=sys.stderr)
        return 1
    places = places_doc.get("places") or {}
    if not isinstance(places, dict) or not isinstance(draft, dict):
        print(
            f"{a.chapter}: skipped: bible.places.json or the draft is not the expected shape",
            file=sys.stderr,
        )
        return 1
    if not places:
        print(f"{a.chapter}: no placed speakers; nothing to do")
        return 0
    try:
        video = frames_mod.source_video(a.data, a.chapter)
        grabber = frames_mod.Frames(video, exe=frames_mod.ffmpeg())
    except frames_mod.FramesError as e:
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    client = _client(a.ollama_url)
    try:
        digest = llm.served_digest(client, a.model)
    except JobFailed as e:
        print(f"{a.chapter}: model failed ({e.reason}: {e.detail})", file=sys.stderr)
        return 1
    if not _sees_images(client, a, config.GEOMETRY_BIBLE_VERSION):
        return 1
    answers: dict = {}
    try:
        entities, skipped = speaker_bible.describe_placed(
            ch, a.data, draft, places, _asker(client, a.model, config.GEOMETRY_BIBLE_VERSION),
            load_config(a.data), grabber, lore=lore, answers=answers,
        )  # fmt: skip
    except bible.BibleError as e:
        print(
            f"{a.chapter}: placed failed: {sorted({p['code'] for p in e.problems})}",
            file=sys.stderr,
        )
        return 1
    except JobFailed as e:
        print(f"{a.chapter}: model failed ({e.reason}: {e.detail})", file=sys.stderr)
        return 1
    _write(folder / "bible.placed.json", {
        "schema": "bible-placed-v1", "chapter": a.chapter, "draft_sha256": sha, "model": a.model,
        "model_digest": digest, "prompt_version": config.GEOMETRY_BIBLE_VERSION, "entities": entities,
    })  # fmt: skip
    fresh = {"schema": "bible-answers-v1", "chapter": a.chapter, "model": a.model, "answers": {}}
    try:  # the draft run's answers file keeps its other speakers; these gain `via: placed`
        old = _read(folder / "bible.answers.json")
    except (OSError, ValueError):
        old = fresh
    if not isinstance(old, dict) or not isinstance(old.get("answers", {}), dict):
        old = fresh  # final review M11: a damaged file is replaced, never a traceback after bible.placed.json
    old.setdefault("answers", {}).update(answers)
    _write(folder / "bible.answers.json", old)
    for s in skipped:
        print(
            f"{s['entity']}: skipped, {s['reason']} {s.get('codes', '')}".rstrip(), file=sys.stderr
        )
    print(
        f"{a.chapter}: {len(entities)} placed descriptions in bible.placed.json; apply them in fleet-review"
    )
    return 3 if skipped else 0


def _bible_seen(a) -> int:
    """ADR 0097 amendment: the draft run's seen suggestions for the existing draft's entities, in bible.seen.json
    keyed by the draft's sha256 (the bible.placed.json pattern, ADR 0080). The draft is only read. No model call, but
    with --movies one to Claude per movie scene (ADR 0112); exit 3 when one of those was left out."""
    import hashlib

    from . import movie_seen
    from .bundle import ChapterError, load_chapter
    from .config import load_config

    folder = a.data / a.chapter
    try:
        raw = (folder / "bible.draft.json").read_bytes()
    except OSError:
        print(
            f"{a.chapter}: skipped: no bible.draft.json to suggest for; make a draft first",
            file=sys.stderr,
        )
        return 1
    try:
        draft = json.loads(raw)
        if not isinstance(draft, dict) or not isinstance(draft.get("entities"), list):
            print(
                f"{a.chapter}: skipped: bible.draft.json is not the expected shape", file=sys.stderr
            )
            return 1
        ch = load_chapter(a.data, a.chapter, a.table, need_bible=False)
        evts = evt.load_scenes(ch.scenes, a.evt_dir) if a.evt_dir is not None else {}
        staged = speaker_bible.seen_beside(ch, a.data, draft, evts)
        sha, left = hashlib.sha256(raw).hexdigest(), []
        path, order = folder / "bible.seen.json", [s["scene"] for s in ch.scenes]
        movies, every = movie_seen.saved(path, sha)
        films = {s["scene"] for s in ch.scenes if s.get("kind") == "movie"}
        movies = {k: v for k, v in movies.items() if k in films}

        def save(movies: dict[str, dict]) -> dict[str, list[dict]]:
            made = {i: list(v) for i, v in staged.items()}
            for (
                i,
                rows,
            ) in every.items():  # a scene with no event file and no movie answer keeps its rows
                made.setdefault(i, []).extend(
                    r for r in rows if r["scene"] not in evts and r["scene"] not in movies
                )
            made = movie_seen.joined(made, movies, order)
            _write(path, {"schema": "bible-seen-v1", "draft_sha256": sha, "suggestions": made,
                          **({"movies": movies} if movies else {})})  # fmt: skip
            return made

        if a.movies:
            people = movie_seen.cast_of(folder, draft, sha)
            n = int(load_config(a.data)["script_run_words"])
            movies, left = movie_seen.suggest(ch, a.data, people, movies, n, save)
        suggestions = save(movies)
    except bible.BibleError as e:
        print(f"{a.chapter}: skipped: {sorted({p['code'] for p in e.problems})}", file=sys.stderr)
        return 1
    except (ChapterError, ValueError, OSError) as e:  # EvtError is a ValueError
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    for line in left:
        print(line)
    n = sum(len(v) for v in suggestions.values())
    print(f"{a.chapter}: {n} seen suggestions for {len(suggestions)} of {len(draft['entities'])} entities "
          "in bible.seen.json; answer them in fleet-review")  # fmt: skip
    return 3 if left else 0


def _keep_old_draft(path: Path) -> None:
    """--replace: rename the draft about to be replaced to bible.draft.<first 12 hex of its sha256>.json, so its
    review rows (keyed by that hash) still have their draft. A copy already kept under that name stays as it is."""
    import hashlib

    if not path.exists():
        return
    kept = path.with_name(f"bible.draft.{hashlib.sha256(path.read_bytes()).hexdigest()[:12]}.json")
    if kept.exists():
        path.unlink()
    else:
        os.replace(path, kept)


def _bible(a) -> int:
    from .bundle import ChapterError, load_chapter
    from .config import load_config

    if a.placed:
        return _bible_placed(a)
    draft_path = a.data / a.chapter / "bible.draft.json"
    if (
        draft_path.exists() and not a.replace
    ):  # final review I3: checked before any work or model call
        print(
            f"{a.chapter}: refused: bible.draft.json is already there. A new draft would leave behind every "
            "edit, merge, split, shot add and click made on it in fleet-review (and unconfirm the bible). "
            "To describe placed speakers, use --placed; to make a new draft anyway, add --replace (the old "
            "draft is kept beside it, named by its hash).",
            file=sys.stderr,
        )
        return 2
    try:
        ch = load_chapter(a.data, a.chapter, a.table, need_bible=False)
    except ChapterError as e:
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    try:  # game-derived inputs are read here, before any model call
        lore = speaker_bible.load_lore(a.lore) if a.lore is not None else None
        evts = evt.load_scenes(ch.scenes, a.evt_dir) if a.evt_dir is not None else None
    except (ValueError, OSError) as e:  # EvtError is a ValueError
        print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
        return 1
    version = config.BIBLE_VERSION if a.frames else config.TEXT_BIBLE_VERSION
    video = None
    if a.frames:  # the video is checked here, before any model call (ADR 0074)
        try:
            video = frames_mod.source_video(a.data, a.chapter)
        except frames_mod.FramesError as e:
            print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
            return 1
    client = _client(a.ollama_url)
    try:
        digest = llm.served_digest(client, a.model)
    except JobFailed as e:
        print(f"{a.chapter}: model failed ({e.reason}: {e.detail})", file=sys.stderr)
        return 1
    if a.frames and not _sees_images(client, a, version):
        return 1
    if a.frames and not a.pick and a.evt_dir is None:
        print(
            "no --evt-dir: code cannot locate any speaker, so every speaker will need placing (ADR 0080); "
            "--pick restores the sf5 pick",
            file=sys.stderr,
        )
    grabber = None
    if video is not None:
        try:
            grabber = frames_mod.Frames(video, exe=frames_mod.ffmpeg())
        except frames_mod.FramesError as e:
            print(f"{a.chapter}: skipped: {e}", file=sys.stderr)
            return 1

    ask = _asker(client, a.model, version)
    answers: dict = {}
    try:
        doc = speaker_bible.run(
            ch,
            a.data,
            ask,
            a.model,
            digest,
            load_config(a.data),
            evts=evts,
            lore=lore,
            answers=answers,
            frames=grabber,
            version=version,
            pick=a.pick,
        )
    except bible.BibleError as e:
        codes = sorted({p["code"] for p in e.problems})
        print(f"{a.chapter}: bible failed: {codes}", file=sys.stderr)
        for p in e.problems[:20]:  # messages hold ids, lengths and caps, never entity text
            print(f"  {p['path']} {p['code']}: {p['message']}", file=sys.stderr)
        if "no-answer" in codes:
            print(f"{a.chapter}: no speaker answered; nothing written", file=sys.stderr)
        return 1
    except JobFailed as e:  # a non-retryable failure stops the run
        print(f"{a.chapter}: model failed ({e.reason}: {e.detail})", file=sys.stderr)
        return 1
    _keep_old_draft(draft_path)
    _write(draft_path, doc)
    # each speaker's final model answer and its attempts' problem codes: game-derived text, beside the draft (ADR 0072)
    _write(
        a.data / a.chapter / "bible.answers.json",
        {
            "schema": "bible-answers-v1",
            "chapter": a.chapter,
            "model": a.model,
            "prompt_version": version,
            "answers": answers,
        },
    )
    for s in doc["skipped"]:
        extra = f" (about {s['tokens']} tokens, room for {s['budget']})" if "tokens" in s else ""
        extra += f" (shots {s['shots'][0]}-{s['shots'][1]})" if "shots" in s else ""
        extra += f" {s['codes']}" if "codes" in s else ""
        extra += (
            f", first answer {s['first_codes']}"
            if s.get("first_codes", s.get("codes")) != s.get("codes")
            else ""
        )
        print(f"{s['scene']} {s.get('entity', '')}: skipped, {s['reason']}{extra}", file=sys.stderr)
        for p in s.get("problems", [])[:5]:  # ids, lengths and caps only, never entity text
            print(f"  {p['path']} {p['code']}: {p['message']}", file=sys.stderr)
    cards = sum(1 for e in doc["entities"] if e.get("needs_place"))
    count = f" ({cards} need placing)" if cards else ""
    kept = sum(1 for x in answers.values() if x["outcome"] == "carried")
    count += f" ({kept} carried from earlier chapters)" if kept else ""
    print(
        f"{a.chapter}: {len(doc['entities'])} entities in bible.draft.json{count}; confirm them in fleet-review"
    )
    return 3 if doc["skipped"] else 0


def entry() -> None:
    raise SystemExit(main())
