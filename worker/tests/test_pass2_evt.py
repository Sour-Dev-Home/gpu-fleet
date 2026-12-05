import pytest
from evt_fixtures import EXTRA, PERSON, build_evt, camera, cmd, place, shown
from fleet_worker.pass2 import evt

A, B, C, PROP = (10, PERSON, 7), (11, PERSON, 8), (12, PERSON, 9), (13, EXTRA, 5)
CAM_A = camera((0, 100, 500))  # looks down -z at the origin: 40 degrees vertical, 16:9
CAM_B = camera((1000, 100, 500))  # the same view from x = 1000
LINES = [{"t": 0.0, "end": 2.0}, {"t": 3.0, "end": 5.0}]
SHOTS = [(1, 0.0, 3.0), (2, 3.0, 8.0)]  # (shot, start, end) in seconds from the scene start


def two_shot_evt(extra=(), objects=(A, B, C, PROP)):
    return evt.parse(build_evt(
        list(objects),
        [
            cmd("MSD_", 0, A[0], place(0, 0, 0)),
            cmd("MSD_", 0, B[0], place(1000, 0, 0)),
            cmd("MSD_", 0, C[0], place(0, 0, 0)),
            cmd("MRgs", 0, C[0], shown(2)),
            cmd("Msg_", 0),
            cmd("Msg_", 90),
            cmd("CSD_", 0, data=CAM_A),
            cmd("CSD_", 90, data=CAM_B),
            *extra,
        ],
    ))  # fmt: skip


def vis(e, lines=LINES, shots=SHOTS):
    return evt.shot_visibility(e, lines, shots)


def test_the_actors_and_which_resource_ids_are_speakers():
    e = two_shot_evt()
    assert [(a.obj, a.kind, a.resource) for a in e.actors] == [
        (10, PERSON, 7),
        (11, PERSON, 8),
        (12, PERSON, 9),
        (13, EXTRA, 5),
    ]
    assert e.speaker_resources() == {
        7,
        8,
        9,
    }  # the extra model (type 0x00040101) is an actor, never a speaker


def test_other_object_types_are_not_actors():
    e = evt.parse(build_evt([(1, 0x4, 6), (2, PERSON, 3)], []))
    assert [a.obj for a in e.actors] == [2]


def test_bytes_that_are_not_an_event_file_are_refused():
    with pytest.raises(evt.EvtError):
        evt.parse(b"NOPE" + bytes(0x100))
    with pytest.raises(evt.EvtError):
        evt.parse(b"EVT\x00")


def test_each_shot_sees_the_actors_its_camera_frames_and_hidden_ones_are_absent():
    got = vis(two_shot_evt())
    assert got == {
        1: {7: "likely"},
        2: {8: "likely"},
    }  # C is hidden by MRgs 2, PROP was never placed


def test_an_actor_near_the_edge_is_only_possible():
    e = two_shot_evt(
        [cmd("MSD_", 0, A[0], place(300, 0, 0))]
    )  # NDC x = 0.93 at 500 away: inside, but near the edge
    assert vis(e)[1] == {7: "possible"}


def test_only_a_head_inside_the_frame_is_only_possible():
    e = two_shot_evt(
        [cmd("MSD_", 0, A[0], place(0, -240, 0))]
    )  # feet and body below the frame, head just in
    assert vis(e)[1] == {7: "possible"}


def test_an_actor_behind_the_camera_is_absent():
    e = two_shot_evt([cmd("MSD_", 0, A[0], place(0, 0, 900))])
    assert 7 not in vis(e)[1]


def test_a_disabled_command_changes_nothing():
    e = two_shot_evt([
        cmd("MSD_", 0, A[0], place(5000, 0, 0), enabled=False),
        cmd("CSD_", 30, data=camera((0, 100, 500), yaw=90), enabled=False),
    ])  # fmt: skip
    assert vis(e) == {1: {7: "likely"}, 2: {8: "likely"}}


def test_a_position_holds_until_the_next_enabled_move():
    e = two_shot_evt(
        [cmd("MSD_", 60, A[0], place(1000, 0, 0))]
    )  # A walks to B's spot before the second camera
    assert vis(e)[2] == {7: "likely", 8: "likely"}
    assert vis(e)[1] == {7: "likely"}


def test_a_camera_move_counts_by_its_end_pose():
    e = two_shot_evt([cmd("CMD_", 91, data=camera((0, 100, 500)), dur=30)])  # shot 2 pans back to A
    assert vis(e)[2] == {7: "likely", 8: "likely"}


def test_a_shot_without_a_camera_start_keeps_the_previous_camera():
    e = two_shot_evt()
    got = vis(e, shots=[(1, 0.0, 3.0), (2, 3.0, 4.0), (3, 4.0, 8.0)])
    assert got[3] == got[2]


def test_a_camera_after_the_last_heard_line_is_placed_after_that_line_ends():
    e = two_shot_evt([cmd("CSD_", 300, data=CAM_A)])  # 5.0 + (300 - 90 - 5) / 30 = 11.8 s
    got = vis(e, shots=[*SHOTS[:1], (2, 3.0, 8.0), (3, 8.0, 14.0)])
    assert got[3] == {7: "likely"}
    assert got[2] == {8: "likely"}


def test_the_default_height_is_used_for_an_unknown_resource_and_a_prop_is_short():
    assert evt.height_of(PERSON, 777) == evt.DEFAULT_HEIGHT
    assert evt.height_of(EXTRA, 777) == evt.PROP_HEIGHT


# --- the speaker's box (bible-sf6) ---


def box(e, t, resource, lines=LINES):
    return evt.speaker_box(e, evt.frame_seconds(e, lines), t, resource)


def test_a_centred_actors_box_is_centred_and_spans_root_to_head():
    x0, y0, x1, y1 = box(two_shot_evt(), 1.0, 7)
    assert (x0 + x1) / 2 == pytest.approx(0.5)
    assert x1 - x0 > 0.05
    # A (resource 7) has the default 170 height, 500 away, the camera 100 up: root at NDC y -0.549, head at +0.384
    assert y0 == pytest.approx((1 - 0.384) / 2, abs=0.005)
    assert y1 == pytest.approx((1 + 0.549) / 2, abs=0.01)
    assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1


def test_the_box_follows_the_camera_active_at_that_time():
    e = two_shot_evt()
    assert box(e, 1.0, 8) is None  # B is off-screen in camera A
    assert box(e, 4.0, 7) is None  # A is off-screen in camera B
    x0, _, x1, _ = box(e, 4.0, 8)
    assert (x0 + x1) / 2 == pytest.approx(0.5)


def test_an_actor_off_screen_has_no_box():
    assert box(two_shot_evt([cmd("MSD_", 0, A[0], place(1000, 0, 0))]), 1.0, 7) is None


def test_a_hidden_actor_has_no_box():
    assert box(two_shot_evt(), 1.0, 9) is None  # C is hidden by MRgs 2


def test_an_actor_behind_the_camera_has_no_box():
    assert box(two_shot_evt([cmd("MSD_", 0, A[0], place(0, 0, 900))]), 1.0, 7) is None


def test_an_actor_only_possibly_in_frame_has_no_box():
    e = two_shot_evt([cmd("MSD_", 0, A[0], place(300, 0, 0))])  # near the edge: "possible"
    assert box(e, 1.0, 7) is None


def test_no_box_before_the_first_camera_or_for_an_unplaced_or_unknown_actor():
    e = two_shot_evt([cmd("CSD_", 600, data=CAM_A)])
    assert box(e, -1.0, 7) is None
    assert box(e, 1.0, 5) is None  # the prop was never placed
    assert box(e, 1.0, 12345) is None
