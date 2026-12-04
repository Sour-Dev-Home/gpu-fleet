"""`fleet-timeline` (ADR 0041): the swimlane SVG of one batch. No broker or Postgres: the fetch is
replaced, or the JSON is read from a file."""

import json
import xml.etree.ElementTree as ET

import pytest
from fleet_broker import progress, timeline
from fleet_broker.timeline import main

VTOKEN = "viewer-token-0123456789abcdefghijklmnop"
ENV = {"FLEET_VIEWER_TOKEN": VTOKEN, "FLEET_BROKER_URL": "http://127.0.0.1:8000"}
NOW = 1_800_000_000.0
T0 = NOW - 1000.0
NS = {"s": "http://www.w3.org/2000/svg"}


def job(job_id, state="done", leased_at=T0, done_at=None, by="pc", **kw):
    j = {
        "job_id": job_id, "scene": "ch1-s7", "shot": 1, "state": state, "attempts": 1,
        "model": "m", "prompt_version": "pass1-v2", "data_class": "footage",
        "enqueued_at": T0 - 5, "leased_at": leased_at, "lease_expires_at": None,
        "leased_by": by, "done_at": done_at, "done_by": by if state == "done" else None,
    }  # fmt: skip
    j.update(kw)
    return j


def body(*jobs, truncated=False, batch="b1"):
    return {"batch": batch, "jobs": list(jobs), "truncated": truncated}


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    def go(argv, answer=(200, None), env=ENV, now=NOW, out="t.svg"):
        asked = []

        def fake(base_url, token, path, allow_http=False):
            assert token == VTOKEN
            asked.append(path)
            return answer

        monkeypatch.setattr(progress, "fetch", fake)
        target = tmp_path / out
        args = [a.replace("OUT", str(target)) for a in argv]
        code = main(args, env=env, now=now)
        c = capsys.readouterr()
        return code, c.out, c.err, asked, target

    return go


def draw(run, *jobs, extra=(), out="t.svg", **kw):
    code, _, err, _, target = run(["b1", "-o", "OUT", *extra], (200, body(*jobs, **kw)), out=out)
    assert code == 0, err
    return target.read_text(encoding="utf-8")


def tree(svg):
    return ET.fromstring(svg)


def bars(svg, kind=None):
    out = []
    for g in tree(svg).iter("{http://www.w3.org/2000/svg}g"):
        cls = g.get("class", "").split()
        if "bar" in cls and (kind is None or kind in cls):
            out.append(g)
    return out


def rect(g):
    return g.find("s:rect", NS)


def texts(svg, cls):
    return [
        "".join(t.itertext())
        for t in tree(svg).iter("{http://www.w3.org/2000/svg}text")
        if cls in t.get("class", "").split()
    ]


def test_done_bars_are_placed_in_proportion_to_their_times(run):
    svg = draw(
        run,
        job("a", leased_at=T0, done_at=T0 + 100),
        job("b", leased_at=T0 + 100, done_at=T0 + 300),
    )
    r1, r2 = (rect(g) for g in bars(svg, "done"))
    span = timeline.PLOT_X1 - timeline.PLOT_X0
    ok = {"abs": 0.01}
    assert float(r1.get("x")) == pytest.approx(timeline.PLOT_X0, **ok)
    assert float(r1.get("width")) == pytest.approx(span * 100 / 300, **ok)
    assert float(r2.get("x")) == pytest.approx(timeline.PLOT_X0 + span * 100 / 300, **ok)
    assert float(r2.get("width")) == pytest.approx(span * 200 / 300, **ok)


def test_one_row_per_worker_sorted_with_count_and_median(run):
    svg = draw(
        run,
        job("a", by="zed", leased_at=T0, done_at=T0 + 10),
        job("b", by="alpha", leased_at=T0, done_at=T0 + 30),
        job("c", by="alpha", leased_at=T0 + 30, done_at=T0 + 90),
        job("d", by="alpha", leased_at=T0 + 90, done_at=T0 + 100),
    )
    assert [t.split()[0] for t in texts(svg, "rowname")] == ["alpha", "zed"]
    sub = texts(svg, "rowstat")
    assert sub == ["3 jobs, median 0:30", "1 job, median 0:10"]
    ys = [float(rect(g).get("y")) for g in bars(svg)]
    assert ys[0] == ys[1] == ys[2] < ys[3]  # alpha's three bars share a row above zed's


def test_a_done_job_is_in_the_row_of_who_finished_it(run):
    j = job("a", by="old", leased_at=T0, done_at=T0 + 10, done_by="new")
    assert [t for t in texts(draw(run, j), "rowname")] == ["new"]


def test_a_leased_job_is_in_the_row_of_its_holder(run):
    j = job("a", "leased", by="holder", lease_expires_at=NOW + 50, done_by="ignored")
    assert [t for t in texts(draw(run, j), "rowname")] == ["holder"]


def test_a_running_bar_ends_at_now_and_has_an_open_end(run):
    svg = draw(
        run,
        job("a", done_at=T0 + 100),
        job("r", "leased", leased_at=T0 + 500, lease_expires_at=NOW + 60, done_at=None),
    )
    (g,) = bars(svg, "running")
    r = rect(g)
    assert float(r.get("x")) + float(r.get("width")) == pytest.approx(
        timeline.PLOT_X1
    )  # now is the right edge
    assert g.find("s:path", NS) is not None and g.find("s:path", NS).get("class") == "arrow"
    assert "running" in tree(svg).find("s:style", NS).text and "running" in "".join(
        texts(svg, "legend")
    )


def test_an_expired_lease_is_stalled_up_to_its_expiry_and_hatched(run):
    svg = draw(
        run,
        job("a", done_at=T0 + 100),
        job("s", "leased", leased_at=T0 + 200, lease_expires_at=T0 + 500),
    )
    assert not bars(svg, "running")
    (g,) = bars(svg, "stalled")
    r = rect(g)
    span = timeline.PLOT_X1 - timeline.PLOT_X0
    assert float(r.get("width")) == pytest.approx(
        span * 300 / 500, abs=0.01
    )  # the axis ends at the expiry
    assert r.get("fill") == "url(#hatch-stalled)"  # a pattern, not colour alone
    assert "stroke-dasharray" in tree(svg).find("s:style", NS).text
    assert "stalled" in "".join(texts(svg, "legend"))


def test_a_lease_expiring_exactly_now_is_stalled(run):
    j = job("s", "leased", leased_at=T0, lease_expires_at=NOW)
    assert len(bars(draw(run, j), "stalled")) == 1


def test_a_dead_job_shows_its_lease_span_and_a_cross(run):
    svg = draw(
        run,
        job("d", "dead", leased_at=T0 + 100, lease_expires_at=T0 + 400, done_by=None),
        job("a", done_at=T0 + 50),
    )
    (g,) = bars(svg, "dead")
    assert float(rect(g).get("width")) > 0
    assert g.find("s:path", NS).get("class") == "cross"
    assert "dead" in "".join(texts(svg, "legend"))


def test_a_dead_job_with_no_expiry_is_a_marker_at_the_lease_start(run):
    svg = draw(
        run,
        job("d", "dead", leased_at=T0 + 100, lease_expires_at=None, done_by=None),
        job("a", done_at=T0 + 50),
    )
    (g,) = bars(svg, "dead")
    assert g.find("s:path", NS).get("class") == "cross" and g.find("s:rect", NS) is None


def test_undrawable_jobs_are_counted_in_the_footer(run):
    svg = draw(
        run,
        job("a", done_at=T0 + 10),
        job("q1", "queued", leased_at=None, by=None),
        job("q2", "queued", leased_at=None, by=None),
        job("q3", "queued", leased_at=None, by=None),
        job("c", "cancelled", leased_at=None, by=None),
        job("o1", "done", leased_at=None, done_at=T0 + 5),
        job("o2", "leased", leased_at=None, lease_expires_at=NOW + 5),
    )
    foot = " | ".join(texts(svg, "footer"))
    assert "3 queued, 1 cancelled, 2 without a lease start" in foot
    assert len(bars(svg)) == 1


def test_footer_has_totals_wall_time_and_truncated(run):
    svg = draw(
        run,
        job("a", done_at=T0 + 100),
        job("b", leased_at=T0 + 60, done_at=T0 + 125),
        job("r", "leased", lease_expires_at=NOW + 5),
        truncated=True,
    )
    foot = " | ".join(texts(svg, "footer"))
    assert "3 jobs, 2 done" in foot
    assert "wall time 2:05" in foot
    assert "truncated" in foot
    assert "truncated" not in " | ".join(
        texts(draw(run, job("a", done_at=T0 + 1), out="u.svg"), "footer")
    )


def test_hostile_names_are_escaped_and_the_svg_stays_well_formed(run):
    evil = '<x&"y>'
    j = job("a", by=evil, done_at=T0 + 10, scene=evil)
    svg = draw(run, j, extra=["--title", evil, "--label", f"{evil}={evil}"])
    root = tree(svg)  # parses
    assert "<x&" not in svg and '"y>' not in svg.split("<style")[0].replace("&quot;", "")
    assert evil in "".join(root.itertext())  # shown as text, not as markup
    ET.fromstring(
        draw(run, job("a", by="p\x1b\x00q", done_at=T0 + 1), out="v.svg")
    )  # control characters too


def test_labels_replace_row_names_and_title_overrides_the_heading(run):
    svg = draw(
        run,
        job("a", by="pc", done_at=T0 + 10),
        job("b", by="colab2", done_at=T0 + 10),
        extra=[
            "--label",
            "pc=RX 9070 (local)",
            "--label",
            "colab2=Colab T4",
            "--title",
            "Cutscene 7",
        ],
    )
    assert texts(svg, "rowname") == ["Colab T4", "RX 9070 (local)"]  # colab2 sorts before pc
    assert texts(svg, "heading") == ["Cutscene 7"]
    assert texts(draw(run, job("a", done_at=T0 + 1), out="w.svg"), "heading") == ["b1"]


def test_rows_stay_sorted_by_real_name_when_labelled(run):
    svg = draw(
        run,
        job("a", by="a", done_at=T0 + 10),
        job("b", by="b", done_at=T0 + 10),
        extra=["--label", "a=Zzz", "--label", "b=Aaa"],
    )
    assert texts(svg, "rowname") == ["Zzz", "Aaa"]


def test_shot_label_inside_a_bar_only_when_it_fits(run):
    svg = draw(
        run,
        job("a", shot=3, done_at=T0 + 500),
        job("b", shot=4, leased_at=T0 + 500, done_at=T0 + 501),
    )
    assert texts(svg, "barlabel") == ["3"]  # one scene: the shot number alone


def test_several_scenes_keep_the_short_scene_in_the_label_and_one_scene_goes_in_the_desc(run):
    svg = draw(
        run,
        job("a", shot=3, done_at=T0 + 500),
        job("b", shot=4, scene="ch1-s8", leased_at=T0 + 500, done_at=T0 + 1000),
    )
    assert texts(svg, "barlabel") == ["s7·3", "s8·4"]
    assert "ch1-s7·" not in "".join(texts(svg, "barlabel"))  # the scene is shortened
    one = draw(run, job("a", shot=3, done_at=T0 + 500), out="one.svg")
    assert "scene ch1-s7" in tree(one).find("s:desc", NS).text
    assert "scene ch1-s7" not in tree(svg).find("s:desc", NS).text


def test_a_bar_has_a_hover_title_with_worker_shot_seconds_attempts(run):
    svg = draw(run, job("a", by="pc", shot=3, attempts=2, done_at=T0 + 42))
    (g,) = bars(svg, "done")
    t = g.find("s:title", NS).text
    assert "pc" in t and "shot 3" in t and "0:42" in t and "attempt 2" in t


def test_svg_is_accessible_and_themed(run):
    svg = draw(run, job("a", done_at=T0 + 100), job("b", by="gpu2", done_at=T0 + 60))
    root = tree(svg)
    assert root.get("role") == "img" and root.get("width") == "960"
    ids = root.get("aria-labelledby")
    assert {e.get("id") for e in (root.find("s:title", NS), root.find("s:desc", NS))} == set(
        ids.split()
    )
    desc = root.find("s:desc", NS).text
    assert "2 jobs" in desc and "2 workers" in desc and "1:40" in desc
    css = root.find("s:style", NS).text
    assert "prefers-color-scheme: dark" in css and "--bg" in css


def test_height_grows_with_the_rows(run):
    one = tree(draw(run, job("a", done_at=T0 + 10)))
    two = tree(draw(run, job("a", done_at=T0 + 10), job("b", by="z", done_at=T0 + 10), out="z.svg"))
    assert float(two.get("height")) > float(one.get("height"))


LADDER = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200]


@pytest.mark.parametrize("span", [10, 45, 100, 330, 1000, 1500, 5400, 20000, 100000, 300000])
def test_ticks_are_on_the_time_ladder_and_four_to_eight(span):
    got = timeline.ticks(span)
    step = got[1] - got[0]
    assert step in LADDER and 4 <= len(got) <= 8 and got[0] == 0 and got[-1] <= span


def test_a_span_beyond_the_ladder_uses_whole_days_and_still_few_ticks():
    got = timeline.ticks(10_000_000)
    assert got[1] % 86400 == 0 and len(got) <= 8


def test_ticks_pick_the_smallest_ladder_step():
    assert timeline.ticks(100) == [0, 15, 30, 45, 60, 75, 90]  # 7 ticks at 15 s, not 2:00 steps
    assert timeline.ticks(1000) == [0, 300, 600, 900]  # 120 s steps would give 9 ticks


def test_one_duration_format_clock_style_everywhere(run):
    assert timeline.clock(45) == "0:45"
    assert timeline.clock(125) == "2:05" and timeline.clock(3725) == "1:02:05"
    assert timeline.clock(5, hours=True) == "0:00:05"
    svg = draw(run, job("a", done_at=T0 + 105, shot=3))
    assert "0:15" in texts(svg, "tick") and "time since the first lease (m:ss)" in texts(
        svg, "tick"
    )
    assert "1m" not in " ".join(texts(svg, "tick") + texts(svg, "footer") + texts(svg, "rowstat"))
    long = draw(run, job("a", done_at=T0 + 100, leased_at=T0 - 4000), out="l.svg")
    assert "time since the first lease (h:mm:ss)" in texts(long, "tick")


def test_nothing_to_draw_still_gives_a_valid_svg(run):
    svg = draw(run, job("q", "queued", leased_at=None, by=None))
    tree(svg)
    assert "1 queued" in " ".join(texts(svg, "footer"))


def test_same_input_same_now_is_byte_identical(run):
    js = [
        job("a", done_at=T0 + 100),
        job("r", "leased", leased_at=T0 + 300, lease_expires_at=NOW + 9),
    ]
    assert draw(run, *js, out="1.svg") == draw(run, *js, out="2.svg")


def test_save_json_then_from_json_redraws_the_same_svg(run, tmp_path, monkeypatch, capsys):
    js = [
        job("a", done_at=T0 + 100),
        job("s", "leased", leased_at=T0 + 100, lease_expires_at=T0 + 300),
    ]
    code, _, err, asked, target = run(
        ["b1", "-o", "OUT", "--save-json", str(tmp_path / "raw.json")], (200, body(*js))
    )
    assert code == 0 and asked == ["/batches/b1/timeline"], err
    saved = json.loads((tmp_path / "raw.json").read_text(encoding="utf-8"))
    assert saved == {
        **body(*js),
        "drawn_at": NOW,
    }  # the broker's fields untouched, plus the fetch time

    def boom(*a, **k):
        raise AssertionError("offline means no network")

    monkeypatch.setattr(progress, "fetch", boom)
    again = tmp_path / "again.svg"
    assert main(["--from-json", str(tmp_path / "raw.json"), "-o", str(again)], env={}, now=NOW) == 0
    assert again.read_bytes() == target.read_bytes()


def test_from_json_without_now_uses_the_latest_event_not_the_clock(tmp_path, monkeypatch):
    p = tmp_path / "raw.json"
    p.write_text(
        json.dumps(
            body(
                job("a", done_at=T0 + 100),
                job("r", "leased", leased_at=T0 + 50, lease_expires_at=T0 + 9999),
            )
        ),
        encoding="utf-8",
    )
    out = tmp_path / "o.svg"
    assert main(["--from-json", str(p), "-o", str(out)], env={}) == 0
    (g,) = bars(out.read_text(encoding="utf-8"), "running")
    assert float(rect(g).get("x")) + float(rect(g).get("width")) == pytest.approx(timeline.PLOT_X1)


def test_an_existing_output_is_not_overwritten_without_force(run, tmp_path):
    (tmp_path / "t.svg").write_text("mine", encoding="utf-8")
    code, _, err, asked, target = run(["b1", "-o", "OUT"], (200, body(job("a", done_at=T0 + 1))))
    assert (
        code == 2
        and "--force" in err
        and asked == []
        and target.read_text(encoding="utf-8") == "mine"
    )
    code, *_ = run(["b1", "-o", "OUT", "--force"], (200, body(job("a", done_at=T0 + 1))))
    assert code == 0 and "<svg" in target.read_text(encoding="utf-8")


def test_a_replace_blocked_for_a_moment_by_a_scanner_is_retried(run, tmp_path, monkeypatch):
    # On Windows os.replace fails with PermissionError while another process (an indexer, a scanner) has the
    # destination open; that is brief, so the write retries instead of failing the run.
    (tmp_path / "t.svg").write_text("mine", encoding="utf-8")
    real, calls = timeline.os.replace, []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        return real(src, dst)

    monkeypatch.setattr(timeline.os, "replace", flaky)
    monkeypatch.setattr(timeline.time, "sleep", lambda s: None)
    code, *_, target = run(["b1", "-o", "OUT", "--force"], (200, body(job("a", done_at=T0 + 1))))
    assert code == 0 and len(calls) == 3 and "<svg" in target.read_text(encoding="utf-8")


def test_an_existing_save_json_is_not_overwritten_without_force(run, tmp_path):
    (tmp_path / "raw.json").write_text("mine", encoding="utf-8")
    code, _, err, _asked, target = run(
        ["b1", "-o", "OUT", "--save-json", str(tmp_path / "raw.json")],
        (200, body(job("a", done_at=T0 + 1))),
    )
    assert (
        code == 2
        and "--force" in err
        and (tmp_path / "raw.json").read_text(encoding="utf-8") == "mine"
        and not target.exists()
    )


@pytest.mark.parametrize(
    "argv, env, answer, code",
    [
        (["b1", "-o", "OUT"], {}, (200, None), 2),  # no token
        (["b1", "-o", "OUT"], {"FLEET_VIEWER_TOKEN": "bad token"}, (200, None), 2),
        (["B_1", "-o", "OUT"], ENV, (200, None), 2),  # bad batch
        (["b1", "-o", "OUT"], ENV, (404, {"detail": "x"}), 1),
        (["b1", "-o", "OUT"], ENV, (500, None), 1),
        (["b1", "-o", "OUT"], ENV, (0, None), 1),
        (["b1", "-o", "OUT", "--label", "noequals"], ENV, (200, None), 2),
        (["b1"], ENV, (200, None), 2),  # no -o
        (["-o", "OUT"], ENV, (200, None), 2),  # neither batch nor --from-json
    ],
)
def test_exit_codes(run, argv, env, answer, code):
    got, out, err, _, target = run(argv, answer, env=env)
    assert got == code and not target.exists()
    assert VTOKEN not in out + err and "bad token" not in out + err


def test_from_json_rejects_a_batch_a_missing_file_and_garbage(run, tmp_path):
    p = tmp_path / "g.json"
    p.write_text("not json", encoding="utf-8")
    out = str(tmp_path / "o.svg")
    assert main(["--from-json", str(p), "-o", out], env={}, now=NOW) == 2
    assert main(["--from-json", str(tmp_path / "nope.json"), "-o", out], env={}, now=NOW) == 2
    p.write_text("[1]", encoding="utf-8")
    assert main(["--from-json", str(p), "-o", out], env={}, now=NOW) == 2
    assert main(["b1", "--from-json", str(p), "-o", out], env={}, now=NOW) == 2


# ---- review round: offline redraw, dead/stalled ends, malformed input, safe writes, badges ----


def test_save_json_records_when_it_was_fetched_so_a_stalled_job_stays_stalled(
    tmp_path, monkeypatch
):
    """No injected now: the fetch clock is time.time(); a redraw later must not need it."""
    js = [
        job("a", done_at=T0 + 100),
        job("s", "leased", leased_at=T0 + 100, lease_expires_at=T0 + 300),
    ]
    monkeypatch.setattr(progress, "fetch", lambda *a, **k: (200, body(*js)))
    monkeypatch.setattr(timeline, "time", type("T", (), {"time": staticmethod(lambda: NOW)}))
    raw, first, again = tmp_path / "raw.json", tmp_path / "1.svg", tmp_path / "2.svg"
    assert main(["b1", "-o", str(first), "--save-json", str(raw)], env=ENV) == 0
    assert json.loads(raw.read_text(encoding="utf-8"))["drawn_at"] == NOW
    assert main(["--from-json", str(raw), "-o", str(again)], env={}) == 0
    assert len(bars(again.read_text(encoding="utf-8"), "stalled")) == 1
    assert again.read_bytes() == first.read_bytes()


def test_a_dead_job_with_a_future_expiry_ends_at_now_and_claims_no_run_time(run):
    svg = draw(
        run,
        job("a", done_at=T0 + 100),
        job("d", "dead", leased_at=T0 + 100, lease_expires_at=NOW + 5000, done_by=None),
    )
    (g,) = bars(svg, "dead")
    r = rect(g)
    assert float(r.get("x")) + float(r.get("width")) == pytest.approx(timeline.PLOT_X1)
    tip = g.find("s:title", NS).text
    assert "lease from 1:40" in tip and "ended by 16:40 at the latest" in tip
    assert "(" not in tip.split("dead", 1)[1]  # no "(900s)" run time


def test_a_stalled_tooltip_is_just_as_honest_and_the_axis_never_passes_now(run):
    svg = draw(run, job("s", "leased", leased_at=T0, lease_expires_at=T0 + 300))
    tip = bars(svg, "stalled")[0].find("s:title", NS).text
    assert "ended by 5:00 at the latest" in tip
    far = draw(
        run,
        job("d", "dead", leased_at=T0, lease_expires_at=NOW + 99999, done_by=None),
        job("a", by="z", leased_at=T0, done_at=T0 + 10),
        out="far.svg",
    )
    (g,) = bars(far, "dead")
    assert float(rect(g).get("width")) == pytest.approx(
        timeline.PLOT_X1 - timeline.PLOT_X0
    )  # the whole axis is T0..now, not T0..expiry


@pytest.mark.parametrize(
    "field, bad",
    [
        ("leased_at", float("inf")),
        ("leased_at", float("nan")),
        ("leased_at", 10**400),
        ("leased_at", True),
        ("done_at", float("inf")),
        ("done_at", float("nan")),
        ("done_at", 10**400),
        ("done_at", 2e12),
        ("done_at", "7"),
    ],
)
def test_malformed_numbers_do_not_traceback(run, field, bad):
    j = job("a", done_at=T0 + 10)
    j[field] = bad
    svg = draw(run, j, job("b", by="z", done_at=T0 + 20))
    tree(svg)
    assert "1 without a lease start" in " ".join(texts(svg, "footer"))


def test_a_huge_or_infinite_lease_expiry_does_not_traceback(run):
    for i, bad in enumerate((float("inf"), float("nan"), 10**400)):
        tree(draw(run, job("s", "leased", lease_expires_at=bad), out=f"{i}.svg"))


def test_the_worker_name_counts_only_if_it_is_a_non_empty_string(run):
    svg = draw(
        run,
        job("a", by="pc", done_at=T0 + 10, done_by=5),  # int done_by beside str leased_by
        job("b", by="pc", done_at=T0 + 10, done_by=["x"]),  # list done_by
        job("c", by="", done_at=T0 + 10, done_by=""),
        job("d", "leased", by=7, lease_expires_at=NOW + 5),
        job("e", "dead", by=None, lease_expires_at=None, done_by=None),
    )
    assert texts(svg, "rowname") == ["pc"] and len(bars(svg)) == 2
    assert "3 without a lease start" in " ".join(texts(svg, "footer"))


def test_a_non_string_scene_and_a_non_int_shot_are_absent(run):
    svg = draw(
        run,
        job("a", shot=3, scene=5, done_at=T0 + 500),
        job("b", shot="x", scene=["s"], leased_at=T0 + 500, done_at=T0 + 1000),
        job("c", shot=True, scene=None, leased_at=T0 + 1000, done_at=T0 + 1500),
        job("d", shot=2.5, leased_at=T0 + 100, done_at=T0 + 600),
    )
    assert texts(svg, "barlabel") == ["3"]


def test_a_broker_answer_of_the_wrong_shape_exits_1(run):
    for answer in ([1, 2], {"batch": "b1"}, {"jobs": "x"}, {"jobs": [1]}, "text"):
        got, _, err, _, target = run(["b1", "-o", "OUT"], (200, answer))
        assert got == 1 and not target.exists() and "Traceback" not in err


@pytest.mark.parametrize("text", ["[]", '{"jobs": 3}', '{"jobs": [{"state": NaN}], "x": Infinity}'])
def test_from_json_with_the_wrong_shape_exits_2_and_odd_numbers_still_draw(tmp_path, text):
    p = tmp_path / "x.json"
    p.write_text(text, encoding="utf-8")
    code = main(["--from-json", str(p), "-o", str(tmp_path / "o.svg")], env={}, now=NOW)
    assert code == (0 if "NaN" in text else 2)


def test_a_drawn_at_that_is_not_a_sane_number_is_ignored(tmp_path):
    p = tmp_path / "x.json"
    d = body(job("r", "leased", leased_at=T0, lease_expires_at=T0 + 50))
    d["drawn_at"] = float("inf")
    p.write_text(json.dumps(d), encoding="utf-8")
    out = tmp_path / "o.svg"
    assert main(["--from-json", str(p), "-o", str(out)], env={}) == 0
    assert len(bars(out.read_text(encoding="utf-8"), "running")) == 1  # the latest event instead


@pytest.mark.parametrize("name", ["p\ud800c", "p￿c", "p￾c", "p\x0bc", "p\x08c"])
def test_characters_xml_cannot_hold_become_question_marks(run, name):
    svg = draw(run, job("a", by=name, done_at=T0 + 10), extra=["--title", name])
    assert "p?c" in "".join(tree(svg).itertext())


def test_a_failure_mid_write_leaves_no_file_and_keeps_an_old_one(run, tmp_path, monkeypatch):
    def boom(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(timeline.os, "replace", boom)
    ans = (200, body(job("a", done_at=T0 + 1)))
    code, _, err, _, _ = run(["b1", "-o", "OUT"], ans)
    assert code == 2 and "Traceback" not in err and list(tmp_path.iterdir()) == []
    (tmp_path / "t.svg").write_text("mine", encoding="utf-8")
    code, *_ = run(["b1", "-o", "OUT", "--force"], ans)
    assert code == 2 and [p.name for p in tmp_path.iterdir()] == ["t.svg"]
    assert (tmp_path / "t.svg").read_text(encoding="utf-8") == "mine"


def test_a_file_that_appears_after_the_existence_check_is_still_not_clobbered(
    run, tmp_path, monkeypatch
):
    """The check-then-write race: pretend the pre-check saw nothing, the file is there anyway."""
    (tmp_path / "t.svg").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(timeline, "_exists", lambda path: False)
    code, *_ = run(["b1", "-o", "OUT"], (200, body(job("a", done_at=T0 + 1))))
    assert code == 2 and (tmp_path / "t.svg").read_text(encoding="utf-8") == "mine"
    assert [p.name for p in tmp_path.iterdir()] == ["t.svg"]


def test_output_and_save_json_may_not_be_the_same_file(run, tmp_path):
    ans = (200, body(job("a", done_at=T0 + 1)))
    same = str(tmp_path / "t.svg")
    code, _, err, asked, target = run(["b1", "-o", "OUT", "--save-json", same, "--force"], ans)
    assert code == 2 and "same" in err and asked == [] and not target.exists()
    other_spelling = str(tmp_path / "." / "t.svg")
    code, _, err, _, target = run(["b1", "-o", "OUT", "--save-json", other_spelling], ans)
    assert code == 2 and not target.exists()


def test_a_done_job_that_finished_before_it_started_is_not_drawn(run):
    svg = draw(run, job("a", done_at=T0 + 10), job("bad", leased_at=T0 + 50, done_at=T0 + 20))
    assert len(bars(svg)) == 1 and texts(svg, "rowstat") == ["1 job, median 0:10"]
    assert "1 without a lease start" in " ".join(texts(svg, "footer"))
    assert "wall time 0:10" in " ".join(texts(svg, "footer"))


def test_one_job_is_not_1_jobs(run):
    assert texts(draw(run, job("a", done_at=T0 + 10)), "footer")[0].startswith("1 job, 1 done")


def test_a_retried_job_gets_a_times_n_badge_and_an_attempt_in_the_tooltip(run):
    svg = draw(
        run,
        job("a", attempts=1, done_at=T0 + 100),
        job("b", attempts=3, leased_at=T0 + 100, done_at=T0 + 200),
    )
    assert texts(svg, "badge") == ["×3"]
    g = bars(svg, "done")[1]
    assert "attempt 3" in g.find("s:title", NS).text
    (badge,) = [t for t in g.iter("{http://www.w3.org/2000/svg}text") if "badge" in t.get("class")]
    r = rect(g)
    end = float(r.get("x")) + float(r.get("width"))
    assert badge.get("text-anchor") == "end" and float(badge.get("x")) == pytest.approx(end - 4)


def test_a_badge_that_does_not_fit_inside_goes_just_past_the_bar_end_on_the_canvas(run):
    svg = draw(
        run,
        job("a", attempts=1, leased_at=T0, done_at=T0 + 1000),
        job("b", attempts=2, by="z", leased_at=T0 + 990, done_at=T0 + 1000),  # a sliver
        job("c", "dead", attempts=3, by="y", leased_at=T0 + 100, lease_expires_at=T0 + 600),
    )
    for g, n in ((bars(svg, "done")[1], "×2"), (bars(svg, "dead")[0], "×3")):
        (b,) = [t for t in g.iter("{http://www.w3.org/2000/svg}text") if "badge" in t.get("class")]
        r = rect(g)
        assert b.text == n and b.get("text-anchor") == "start"
        assert float(b.get("x")) >= float(r.get("x")) + float(r.get("width"))
        assert float(b.get("x")) + 20 <= timeline.WIDTH  # still on the canvas


def test_a_stalled_label_has_a_solid_backing_in_the_bar_colour(run):
    svg = draw(
        run,
        job("a", shot=3, done_at=T0 + 100),
        job("s", "leased", shot=9, leased_at=T0 + 100, lease_expires_at=T0 + 900),
    )
    g = bars(svg, "stalled")[0]
    kids = [c.get("class") for c in g]
    assert kids.index("labelbg") < kids.index("barlabel")
    css = tree(svg).find("s:style", NS).text
    assert ".stalled .labelbg{fill:var(--stall-bg)}" in css


def test_parse_labels():
    assert timeline.parse_labels(["pc=Maintainer PC", "a=b=c"]) == {
        "pc": "Maintainer PC",
        "a": "b=c",
    }
    assert timeline.parse_labels([]) == {}
    for bad in ("nolabel", "=text", "name="):
        with pytest.raises(ValueError, match="--label wants NAME=TEXT"):
            timeline.parse_labels([bad])
