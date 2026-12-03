"""`fleet-review demo` (ADR 0047): made-up data that shows every queue reason, and nothing real."""

import pytest
from fleet_review.demo import DemoError, build
from fleet_review.pages import status_of
from fleet_review.sources import load_card_draft, load_scenes
from fleet_review.state import build_queue, scene_views
from fleet_review.store import Store


@pytest.fixture
def calls():
    return []


@pytest.fixture
def fake_ffmpeg(calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(b"synthetic")

    return run


def test_demo_shows_every_queue_reason_and_status(tmp_path, fake_ffmpeg):
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    store = Store(data / "review" / "corrections.db")
    scenes = load_scenes(data)
    drafts = {s.scene: d for s in scenes if (d := load_card_draft(data, s.scene))}
    queue = build_queue(scenes, store, drafts)
    assert sorted({i.rank for i in queue}) == [1, 2, 3, 4, 5]
    assert any(i.panel == "card" for i in queue), "the card panel shows too"
    statuses = {status_of(v)[1] for v in scene_views(scenes, store).values()}
    assert {"confirmed", "described by hand", "conflict", "stale", "not reviewed"} <= statuses


def test_demo_video_is_a_generated_test_pattern(tmp_path, fake_ffmpeg, calls):
    build(tmp_path / "demo", run=fake_ffmpeg)
    (argv,) = calls
    assert argv[argv.index("-f") + 1] == "lavfi" and "testsrc2" in argv[argv.index("-i") + 1]
    assert "rate=60" in argv[argv.index("-i") + 1], "the real source is 60 fps; so is the demo"


def test_demo_refuses_a_folder_that_is_not_a_demo(tmp_path, fake_ffmpeg):
    real = tmp_path / "footage"
    real.mkdir()
    (real / "keep.txt").write_text("not a demo", encoding="utf-8")
    with pytest.raises(DemoError):
        build(real, run=fake_ffmpeg)
    assert (real / "keep.txt").read_text(encoding="utf-8") == "not a demo"


def test_demo_refuses_a_file_as_its_folder(tmp_path, fake_ffmpeg):
    f = tmp_path / "notes.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(DemoError):
        build(f, run=fake_ffmpeg)


def test_demo_refuses_links_inside_its_folder(tmp_path, fake_ffmpeg):
    # A shared temp folder: someone else's marker plus a link would make the demo write into their target.
    data, victim = tmp_path / "demo", tmp_path / "victim"
    data.mkdir()
    victim.mkdir()
    (data / ".fleet-review-demo").write_text("", encoding="utf-8")
    try:
        (data / "d1").symlink_to(victim, target_is_directory=True)
    except OSError:
        # Windows without the symlink right: a junction, which any user can make, does the same
        import _winapi

        _winapi.CreateJunction(str(victim), str(data / "d1"))
    with pytest.raises(DemoError):
        build(data, run=fake_ffmpeg)
    assert list(victim.iterdir()) == []


def test_demo_command_refuses_real_data_and_exits_2(tmp_path, capsys):
    from fleet_review import cli

    (tmp_path / "ch1").mkdir()
    assert cli.main(["demo", "--data", str(tmp_path), "--no-browser"]) == 2
    assert "not a demo folder" in capsys.readouterr().err


def test_demo_rebuild_starts_from_a_fresh_log_and_reuses_the_video(tmp_path, fake_ffmpeg, calls):
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    store = Store(data / "review" / "corrections.db")
    store.add("d1-s006", "border.start", "set", 105.0)
    store.close()
    build(data, run=fake_ffmpeg)
    assert len(calls) == 1, "the video is made once"
    store = Store(data / "review" / "corrections.db")
    assert store.history("d1-s006") == []
    store.close()
