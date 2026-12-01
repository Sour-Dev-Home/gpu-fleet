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
    assert sub == ["3 jobs, median 30s", "1 job, median 10s"]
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
    assert "wall time 2m05s" in foot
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
    assert texts(svg, "barlabel") == ["s7·3"]
    assert "ch1-s7·" not in "".join(texts(svg, "barlabel"))  # the scene is shortened


def test_a_bar_has_a_hover_title_with_worker_shot_seconds_attempts(run):
    svg = draw(run, job("a", by="pc", shot=3, attempts=2, done_at=T0 + 42))
    (g,) = bars(svg, "done")
    t = g.find("s:title", NS).text
    assert "pc" in t and "shot 3" in t and "42s" in t and "attempts 2" in t


def test_svg_is_accessible_and_themed(run):
    svg = draw(run, job("a", done_at=T0 + 100), job("b", by="gpu2", done_at=T0 + 60))
    root = tree(svg)
    assert root.get("role") == "img" and root.get("width") == "960"
    ids = root.get("aria-labelledby")
    assert {e.get("id") for e in (root.find("s:title", NS), root.find("s:desc", NS))} == set(
        ids.split()
    )
    desc = root.find("s:desc", NS).text
    assert "2 jobs" in desc and "2 workers" in desc and "1m40s" in desc
    css = root.find("s:style", NS).text
    assert "prefers-color-scheme: dark" in css and "--bg" in css


def test_height_grows_with_the_rows(run):
    one = tree(draw(run, job("a", done_at=T0 + 10)))
    two = tree(draw(run, job("a", done_at=T0 + 10), job("b", by="z", done_at=T0 + 10), out="z.svg"))
    assert float(two.get("height")) > float(one.get("height"))


def test_ticks_are_nice_and_few():
    assert [timeline.nice_step(x) for x in (0.2, 1, 3, 7, 12, 180, 4000)] == [
        1,
        1,
        5,
        10,
        20,
        200,
        5000,
    ]
    assert (
        timeline.fmt_tick(45) == "45s"
        and timeline.fmt_tick(125) == "2:05"
        and timeline.fmt_tick(3725) == "1:02:05"
    )
    assert 2 <= len(timeline.ticks(1000)) <= 7 and timeline.ticks(1000)[:3] == [0, 200, 400]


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
    assert json.loads((tmp_path / "raw.json").read_text(encoding="utf-8")) == body(*js)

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
