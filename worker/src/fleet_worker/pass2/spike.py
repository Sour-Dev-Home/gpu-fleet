"""The model spike (spec section 10): blind A/B answers per scene, the maintainer's rubric, code metrics and the
decision rule. Pure functions; cli.py does files and model calls. The key (which model is A) is sealed in
spike-key.json until scoring ends."""

import html
import random
from dataclasses import dataclass

from .config import caps_of

ACCURACY = {"correct": 2, "minor": 1, "wrong": 0}
RUBRIC_KEYS = ("accuracy", "repeats", "resolves", "importance", "listen", "person")
MARGIN = 1.15  # on equal wrong, the challenger needs at least 115% of the incumbent's summed score


class RubricError(ValueError):
    pass


def seal(
    scenes: list[str], models: tuple[str, str], rng: random.Random
) -> dict[str, dict[str, str]]:
    out = {}
    for s in sorted(scenes):
        a, b = models if rng.random() < 0.5 else (models[1], models[0])
        out[s] = {"A": a, "B": b}
    return out


def check_rubric(r) -> None:
    if not isinstance(r, dict) or set(r) != set(RUBRIC_KEYS):
        raise RubricError("a rubric is {accuracy, repeats, resolves, importance, listen, person}")
    ok = (
        r["accuracy"] in ACCURACY
        and r["repeats"] in ("yes", "no")
        and r["resolves"] in ("yes", "no", "n.a.")
        and r["importance"] in ("yes", "no")
        and isinstance(r["listen"], int) and not isinstance(r["listen"], bool) and 1 <= r["listen"] <= 3
        and r["person"] in ("yes", "no", "n.a.")
    )  # fmt: skip
    if not ok:
        raise RubricError("a rubric value is outside its scale")


def entry_score(r: dict) -> int:
    """accuracy 0-2, repeats dialogue no = 1, resolves a reference yes = 1, importance agrees yes = 1,
    listenability 1-3 as 0-2, right person yes = 1; n.a. scores nothing."""
    check_rubric(r)
    return (
        ACCURACY[r["accuracy"]]
        + (r["repeats"] == "no")
        + (r["resolves"] == "yes")
        + (r["importance"] == "yes")
        + (r["listen"] - 1)
        + (r["person"] == "yes")
    )


@dataclass(frozen=True)
class Totals:
    model: str
    entries: int
    wrong: int
    score: int


def tally(
    key: dict, scores: dict, expected: dict[str, list[str]] | None = None
) -> dict[str, Totals]:
    """scores: {scene: {entry id: {"A": rubric, "B": rubric}}}, as the sheet saves it. expected: {scene: entry ids}
    from the bundles; when given, every entry of every sealed scene must be scored on both sides or tally refuses
    with the list of gaps (an unscored radio group is never read as a zero)."""
    acc: dict[str, tuple[int, int, int]] = {}
    for scene, entries in scores.items():
        if scene not in key:
            raise RubricError(f"{scene}: not in the spike key")
        for eid, ab in entries.items():
            if not isinstance(ab, dict) or set(ab) != {"A", "B"}:
                raise RubricError(f"{scene} {eid}: score both A and B")
            for side in ("A", "B"):
                try:
                    check_rubric(ab[side])  # before any field is read
                except RubricError as e:
                    raise RubricError(f"{scene} {eid} {side}: {e}") from None
                m = key[scene][side]
                n, w, s = acc.get(m, (0, 0, 0))
                acc[m] = (n + 1, w + (ab[side]["accuracy"] == "wrong"), s + entry_score(ab[side]))
    if expected is not None:
        gaps = [
            f"{scene} {eid} {side}"
            for scene in sorted(key)
            for eid in expected.get(scene, [])
            for side in ("A", "B")
            if not isinstance(scores.get(scene, {}).get(eid), dict)
            or not isinstance(scores[scene][eid].get(side), dict)
        ]
        if gaps:
            raise RubricError(f"{len(gaps)} unscored: " + "; ".join(gaps))
    return {m: Totals(m, *v) for m, v in acc.items()}


@dataclass(frozen=True)
class Decision:
    winner: str
    why: str


def decide(totals: dict[str, Totals], incumbent: str) -> Decision:
    """Spec section 10: fewer wrong answers wins. On equal wrong the challenger (the larger model) wins only if
    its score is at least 1.15 x the incumbent's AND above zero; both zero keeps the incumbent."""
    if len(totals) != 2 or incumbent not in totals:
        raise ValueError("decide needs the incumbent and one challenger")
    inc = totals[incumbent]
    ch = next(t for m, t in totals.items() if m != incumbent)
    if inc.entries != ch.entries:
        raise ValueError("both models must be scored on the same entries")
    if ch.wrong != inc.wrong:
        win, lose = (ch, inc) if ch.wrong < inc.wrong else (inc, ch)
        return Decision(win.model, f"fewer wrong: {win.wrong} against {lose.wrong}")
    if ch.score > 0 and ch.score >= MARGIN * inc.score:
        return Decision(
            ch.model, f"equal wrong ({ch.wrong}); score {ch.score} >= 1.15 x {inc.score}"
        )
    return Decision(
        inc.model, f"equal wrong ({inc.wrong}); score {ch.score} < 1.15 x {inc.score}, or zero"
    )


def code_metrics(bundle: dict, answer: dict, cfg: dict, cps: float) -> dict:
    """What code counts on one answer before any validation: ids missing or extra, texts over their type's cap, and
    briefs that do not fit their room at the speech rate (less the margin). Name leaks and copy runs need Task 2's
    rules and per-entry checks the hand-built bundles lack: in the spike the maintainer judges them ("right person",
    "repeats dialogue"); Task 8's runner records rule 5 and 7 failures before the retry per model from then on."""
    want = {e["id"]: e for e in bundle["entries"]}
    got = {e.get("id"): e for e in answer.get("entries", []) if isinstance(e, dict)}
    out = {
        "missing": len(set(want) - set(got)),
        "extra": len(set(got) - set(want)),
        "cap_hits": 0,
        "no_fit": 0,
    }
    for eid, e in got.items():
        if eid not in want:
            continue
        bcap, fcap = caps_of(want[eid]["type"], cfg)
        brief, full = str(e.get("brief", "")).strip(), str(e.get("full", "")).strip()
        out["cap_hits"] += (len(brief) > bcap) + (len(full) > fcap)
        room = want[eid].get("room")
        if room is not None and len(brief) / cps > room - cfg["gap_margin"]:
            out["no_fit"] += 1
    return out


def _texts(answer: dict) -> dict[str, dict]:
    return {e["id"]: e for e in answer.get("entries", []) if isinstance(e, dict) and "id" in e}


SHEET_JS = """
const scores = {};
function pick(el) { const [s, id, side, k] = el.name.split('|'); scores[s] ??= {}; scores[s][id] ??= {};
  scores[s][id][side] ??= {}; scores[s][id][side][k] = k === 'listen' ? Number(el.value) : el.value; }
document.querySelectorAll('input[type=radio]').forEach(el => el.addEventListener('change', () => pick(el)));
document.querySelectorAll('button.say').forEach(b => b.addEventListener('click', () => {
  speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(b.dataset.text)); }));
document.getElementById('save').addEventListener('click', () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(scores, null, 1)], {type: 'application/json'}));
  a.download = 'scores.json'; a.click(); });
"""
SCALES = (("accuracy", ("correct", "minor", "wrong")), ("repeats", ("no", "yes")),
          ("resolves", ("yes", "no", "n.a.")), ("importance", ("yes", "no")), ("listen", ("1", "2", "3")),
          ("person", ("yes", "no", "n.a.")))  # fmt: skip


def render_sheet(bundles: dict, answers: dict, clips: dict) -> str:
    """A self-contained local page: per scene and entry, the shots' clips, then A's and B's texts with a Speak
    button and the rubric; Save downloads scores.json. answers: {scene: {"A": answer, "B": answer}} (already
    blinded: no model names reach this function). clips: {scene: {shot: relative clip path}}."""
    e = html.escape
    parts = [
        "<!doctype html><meta charset=utf-8><title>pass 2 spike: blind scoring</title>",
        "<p>Score A and B per entry. Speak uses this browser's voice. Save writes scores.json.</p>",
    ]
    for scene in sorted(bundles):
        parts.append(f"<h2>{e(scene)}</h2>")
        a, b = _texts(answers[scene]["A"]), _texts(answers[scene]["B"])
        for entry in bundles[scene]["entries"]:
            eid = entry["id"]
            parts.append(f"<section><h3>{e(eid)} ({e(entry['type'])})</h3>")
            for shot in entry.get("shots", []):
                src = clips.get(scene, {}).get(shot)
                if src:
                    parts.append(f"<video controls preload=none width=320 src='{e(src)}'></video>")
            for side, t in (("A", a.get(eid, {})), ("B", b.get(eid, {}))):
                brief, full = str(t.get("brief", "")), str(t.get("full", ""))
                parts.append(
                    f"<div><b>{side}</b> [{e(str(t.get('importance', '-')))}] {e(brief)}"
                    f" <button class=say data-text='{e(brief)}'>Speak</button><br><i>{e(full)}</i></div>"
                )
                for k, values in SCALES:
                    radios = "".join(
                        f"<label><input type=radio name='{e(scene)}|{e(eid)}|{side}|{k}' value='{v}'>{v}</label>"
                        for v in values
                    )
                    parts.append(f"<div>{k}: {radios}</div>")
            parts.append("</section>")
    parts.append(f"<button id=save>Save scores.json</button><script>{SHEET_JS}</script>")
    return "\n".join(parts)
