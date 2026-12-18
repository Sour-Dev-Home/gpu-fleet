"""The v2 join (spec section 4): code builds every entry, its anchor, room and play order; the model only fills text.
Which line a shot belongs to is still v1's join (rules.join): snap forward with T in-engine, the line before the gap in
movies. A copy lives in fleet_review/pass2rules.py (Task 6); both run review/tests/golden/pass2v2/skeleton-*.json."""

import math

from .rules import FIXED, join, key_of

RANK = {"orientation": 0, "card": 0, "box": 1, "choice": 1, "silent": 2, "recap": 3}


def silent_runs(shots: list[int], starts: dict[int, float], lo: float, hi: float, shot_min: float,
                running: bool) -> list[dict]:  # fmt: skip
    """The shots shown in [lo, hi), one run per shot; a run shorter than shot_min joins the run before (the first
    joins the next). A shot lasts until the scene's next shot starts or hi. running: a shot that began before lo
    counts from lo (movies, openings); otherwise only shots starting at or after lo (in-engine: the box entry already
    describes the shot on screen at the voice's end)."""
    later = sorted(starts.values())
    segs = []
    for s in sorted(shots, key=lambda s: (starts[s], s)):
        if not running and starts[s] < lo:
            continue
        a = max(lo, starts[s])
        b = min([hi] + [t for t in later if t > starts[s]])
        if b > a:
            segs.append({"shots": [s], "from": a, "to": b})
    runs: list[dict] = []
    for g in segs:
        if runs and round(g["to"] - g["from"], 6) < shot_min:
            runs[-1] = {
                "shots": runs[-1]["shots"] + g["shots"],
                "from": runs[-1]["from"],
                "to": g["to"],
            }
        else:
            runs.append(g)
    if len(runs) > 1 and round(runs[0]["to"] - runs[0]["from"], 6) < shot_min:
        first = runs.pop(0)
        runs[0] = {
            "shots": first["shots"] + runs[0]["shots"],
            "from": first["from"],
            "to": runs[0]["to"],
        }
    return runs


def _line_entry(x: dict, key: str, type_: str, shots: list[int], when: float) -> dict:
    return {"id": f"{type_}:{key}", "type": type_, "event": x["event"], "order": x["order"], "label": x.get("label"),
            "occurrence": x.get("occurrence"), "shots": shots, "_when": when}  # fmt: skip


def cue_time(
    t: float, spans: list[tuple[float, float]], end: float, limit: float | None = None
) -> tuple[float, float, bool]:
    """ADR 0115: where a movie cue sits and how long the quiet after it lasts, both in the movie's own seconds, and
    whether it had to sit over speech. t is the start of the cue's first shot; spans are the spoken lines as (start,
    end); limit is the start of the shot after the cue's last shot (None: no later shot). The cue sits at t when t is
    in silence, else at the end of the speech playing at t (the first silence at or after t; overlapping lines are one
    stretch), never mid-line. The silence lasts to the start of the next spoken line, or to `end` when none follows.
    When that first silence comes after `limit` the cue would land in a later shot: it sits at the end of the line
    playing at t instead (never past limit), has no silence after it, and the third value is True.
    Keep identical to fleet_review.pass2rules.cue_time."""
    at = t
    moved = True
    while moved:
        moved = False
        for a, b in spans:
            if round(a, 6) <= round(at, 6) < round(b, 6):
                at, moved = b, True
    if limit is not None and round(at, 6) > round(limit, 6):
        ends = [b for a, b in spans if round(a, 6) <= round(t, 6) < round(b, 6)]
        return min(min(ends, default=limit), limit), 0.0, True
    after = min((a for a, _ in spans if round(a, 6) >= round(at, 6)), default=end)
    return at, max(0.0, after - at), False


def _fits_of(e: dict) -> float:
    return (
        e["fits_chars"] if "fits_chars" in e else e["_fits"]
    )  # a movie cue keeps its gap's size privately (ADR 0115)


def merge_small_cues(entries: list[dict], starts: dict[int, float], min_chars: float) -> list[dict]:
    """ADR 0114: a movie cue whose gap holds fewer than min_chars characters gives its shots to the nearest movie cue
    that has room (by _when; a tie goes to the later one, so a cue never describes ahead of the picture), and is
    removed. The receiver keeps its own timing and lists the removed cues' `at` in merged_from. With no cue that has
    room the shots go to the recap. ADR 0115 turned it off (cue_min_chars 0); a non-zero value still works.
    Keep identical to fleet_review.pass2rules.merge_small_cues."""
    silents = [e for e in entries if e["type"] == "silent"]
    roomy = [e for e in silents if _fits_of(e) >= min_chars]
    small = sorted((e for e in silents if _fits_of(e) < min_chars), key=lambda e: e["_when"])
    if not small:
        return entries
    recap = next(e for e in entries if e["type"] == "recap")
    for s in small:
        to = max(
            roomy,
            key=lambda r: (-round(abs(r["_when"] - s["_when"]), 6), r["_when"]),
            default=recap,
        )
        to["shots"] = sorted([*to["shots"], *s["shots"]], key=lambda n: (starts[n], n))
        if to is not recap:
            to.setdefault("merged_from", []).append(s["at"])
    gone = {id(s) for s in small}
    return [e for e in entries if id(e) not in gone]


def build_skeleton(kind: str, start: float, end: float, lines: list[dict], unplaced: list[dict], shots: list[dict],
                   cfg: dict, cps: float, *, choices: frozenset = frozenset(),
                   boxes: dict | None = None) -> dict:  # fmt: skip
    j = join(kind, start, end, lines, shots, cfg)
    starts = {s["shot"]: s["start"] for s in shots}
    by_time = sorted(lines, key=lambda x: (x["t"], x["order"]))
    groups = {key_of(g["event"], g["order"]): g for g in j["lines"]}
    smin, shmin, margin = cfg["silent_min"], cfg["silent_shot_min"], cfg["gap_margin"]
    entries: list[dict] = []
    unsure: dict[str, list[int]] = {}

    def fits(room: float) -> int:
        return max(0, math.floor((room - margin) * cps))

    spans = [(x["t"], x["end"]) for x in by_time]

    def cue(shots_: list[int], room: float) -> dict:
        """ADR 0115: a movie cue's timing, from the shot it describes. _fits is private: only a non-zero cue_min_chars reads it."""
        shot_t = max(start, min(starts[s] for s in shots_))
        later = [
            v for v in starts.values() if round(v, 6) > round(max(starts[s] for s in shots_), 6)
        ]
        at, after_s, over = cue_time(shot_t, spans, end, min(later, default=end))
        return {"shot_at": round(shot_t - start, 2), "at": round(at - start, 3), "silence_after": round(after_s, 2),
                "_fits": fits(room), "_when": at, "_over": over}  # fmt: skip

    def silent(run: dict, after: str | None, base: float, estimated: bool) -> dict:
        room = round(run["to"] - run["from"], 3)
        e = {"type": "silent", "shots": run["shots"], "after": after}
        if kind == "evt":
            e.update(room=room, fits_chars=fits(room), _when=run["from"],
                     offset=round(run["from"] - base, 3), estimated=estimated)  # fmt: skip
        else:
            e.update(cue(run["shots"], room))
        return e

    first_onset = by_time[0]["t"] if by_time else end
    if kind == "evt":
        room = round(first_onset - start, 3)
        entries.append({"id": "orientation", "type": "orientation", "shots": j["summary"]["shots"], "room": room,
                        "fits_chars": fits(room), "_when": -math.inf})  # fmt: skip
    else:
        entries.append({"id": "card", "type": "card", "shots": [], "_when": -math.inf})
        entries.append({"id": "recap", "type": "recap", "shots": [], "_when": math.inf})
    if round(first_onset - start, 6) >= smin:
        for run in silent_runs(
            j["summary"]["shots"], starts, start, first_onset, shmin, running=True
        ):
            entries.append(silent(run, None, start, False))
    for i, x in enumerate(by_time):
        k = key_of(x["event"], x["order"])
        owned = groups[k]["shots"] if k in groups else []
        nxt = by_time[i + 1] if i + 1 < len(by_time) else None
        nk = key_of(nxt["event"], nxt["order"]) if nxt else None
        if kind == "evt" and boxes is not None and k in boxes:
            lo = boxes[k][1]
            hi = boxes[nk][0] if nk in boxes else (nxt["t"] if nxt else end)
            estimated = False
        else:
            lo, hi = x["end"], (nxt["t"] if nxt else end)
            estimated = kind == "evt"
        long = round(hi - lo, 6) >= smin
        if kind == "evt":
            stays = [s for s in owned if not long or starts[s] < lo]
            if stays or k in choices:
                entries.append(
                    _line_entry(x, k, "choice" if k in choices else "box", stays, x["t"])
                )
            if long:
                for run in silent_runs(owned, starts, lo, hi, shmin, running=False):
                    entries.append(silent(run, k, lo, estimated))
                    if estimated:
                        unsure.setdefault(k, []).append(len(entries) - 1)
        elif owned:
            if long:
                for run in silent_runs(owned, starts, lo, hi, shmin, running=True):
                    entries.append(silent(run, k, lo, False))
            else:
                g = groups[k]
                entries.append(
                    {"type": "silent", "shots": owned, "after": k, **cue(owned, g["gap"])}
                )
    for u in sorted(unplaced, key=lambda u: u["order"]):
        k = key_of(u["event"], u["order"])
        if k in choices:
            before = max((x["t"] for x in by_time if x["order"] < u["order"]), default=start)
            entries.append(_line_entry({**u, "occurrence": None}, k, "choice", [], before + 1e-6))
    if kind == "movie":
        entries = merge_small_cues(entries, starts, cfg["cue_min_chars"])
    unsure_ids = {id(entries[i]) for idx in unsure.values() for i in idx}
    entries.sort(key=lambda e: (e["_when"], RANK[e["type"]]))
    n = 0
    for seq, e in enumerate(entries, 1):
        if e["type"] == "silent":
            n += 1
            e["id"] = f"silent:{n}"
        e["seq"] = seq
        if e["type"] in FIXED:
            e["importance"] = FIXED[e["type"]]
    reasons = []
    for k in unsure:
        ids = [e["id"] for e in entries if id(e) in unsure_ids and e["after"] == k]
        reasons.append(f"{', '.join(ids)} follow line {k}: the gap may include the recorder's wait at the open box "
                       "(no boxes.json)")  # fmt: skip
    flags = list(j["flags"]) + ([{"flag": "silent-unsure", "reasons": reasons}] if reasons else [])
    over = [e["id"] for e in entries if e.get("_over")]
    if over:  # ADR 0115: a soft flag, only for the reviewer
        flags.append({"flag": "cue-over-speech", "reasons": [
            f"{i} sits at the end of the line speaking over its shot, not in a silence" for i in over]})  # fmt: skip
    out = [{k: v for k, v in e.items() if not k.startswith("_")} for e in entries]
    return {"entries": out, "flags": flags, "firstLineAt": j.get("firstLineAt")}
