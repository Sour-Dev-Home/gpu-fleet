"""Speaker-first bible, stages 1-2 (ADR 0072): the cast from the script's speakers and candidate shots from line
timing. Code only: no model."""

from pathlib import Path

from .bundle import Chapter, Skip, scene_shots
from .rules import key_of


def spread(items: list[dict], scene_order: list[str], limit: int) -> list[dict]:
    """At most `limit` items: each scene's first (in time) before any scene's second, then back in (scene, t)
    order. The page's rule for speaker cards."""
    pos = {s: i for i, s in enumerate(scene_order)}
    by: dict[str, list[dict]] = {}
    for x in sorted(items, key=lambda x: (pos.get(x["scene"], len(pos)), x["t"])):
        by.setdefault(x["scene"], []).append(x)
    out: list[dict] = []
    rank = 0
    while len(out) < limit and any(rank < len(v) for v in by.values()):
        for s in sorted(by, key=lambda s: pos.get(s, len(pos))):
            if rank < len(by[s]) and len(out) < limit:
                out.append(by[s][rank])
        rank += 1
    return sorted(out, key=lambda x: (pos.get(x["scene"], len(pos)), x["t"]))


def cast(ch: Chapter, data: Path, limit: int) -> list[dict] | Skip:
    """One entry per names.json speaker with a timed line (lines.json) in the chapter's confirmed scenes. A line's
    candidate is the shot holding its start (shot spans: start to the next shot's start, the last to the scene end);
    a line that runs past a cut also adds the shot its end falls in. One candidate per (scene, shot)."""
    order = [s["scene"] for s in ch.scenes]
    row = {(r["scene"], r["order"]): r for r in ch.rows}
    known = {sp["speaker"] for sp in ch.names}
    found: dict[str, list[dict]] = {}
    for s in ch.scenes:
        shots = scene_shots(data, s["scene"], s["start"])
        if isinstance(shots, Skip):
            return shots
        mine = sorted(shots, key=lambda x: x["start"])
        ends = [n["start"] for n in mine[1:]] + [s["end"] - s["start"]]
        spans = [(x["shot"], x["start"], e) for x, e in zip(mine, ends, strict=True)]
        for x in sorted((x for x in ch.lines if x["scene"] == s["scene"]), key=lambda x: x["t"]):
            who = (row.get((x["event"], x["order"])) or {}).get("speakerName")
            if who not in known:
                continue
            t, end = x["t"] - s["start"], x["end"] - s["start"]
            start_shot = next((n for n, a, b in spans if a <= t < b), None)
            if start_shot is None:
                continue
            shots_here = [start_shot]
            # only a line that is still playing after a cut adds the shot it ends in (none when end <= t)
            end_shot = next((n for n, a, b in spans if a < end <= b), None) if end > t else None
            if end_shot is not None and end_shot != start_shot:
                shots_here.append(end_shot)
            have = {(c["scene"], c["shot"]) for c in found.get(who, [])}
            for n in shots_here:
                if (s["scene"], n) not in have:
                    found.setdefault(who, []).append(
                        {
                            "scene": s["scene"],
                            "shot": n,
                            "line": key_of(x["event"], x["order"]),
                            "t": round(t, 3),
                        }
                    )
    pos = {s: i for i, s in enumerate(order)}
    first = {w: min(c, key=lambda x: (pos[x["scene"]], x["t"])) for w, c in found.items()}
    out = []
    for who in sorted(found, key=lambda w: (pos[first[w]["scene"]], first[w]["t"])):
        f = first[who]
        out.append(
            {
                "speaker": who,
                "first": {"scene": f["scene"], "shot": f["shot"]},
                "candidates": spread(found[who], order, limit),
            }
        )
    return out
