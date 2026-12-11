from fleet_worker.dense import pick


def grid(seconds, fps=60):
    return [i / fps for i in range(round(seconds * fps))]


def test_a_two_second_shot_gets_four_per_second_between_the_edges():
    t = grid(2.0)
    got = [t[i] for i in pick(t, 2.0)]
    assert got[0] == t[12] and abs(got[-1] - 1.8) < 0.02  # 0.2 s edges
    assert len(got) == 8  # 0.2, 0.45, ... 1.7 (7 picks), then the 1.8 edge


def test_a_long_shot_is_capped_at_sixteen_spread_over_the_whole_shot():
    t = grid(8.0)
    got = pick(t, 8.0)
    assert len(got) == 16 and t[got[0]] < 0.3 and t[got[-1]] > 7.7


def test_a_shot_under_one_second_takes_every_frame_up_to_the_cap():
    assert pick(grid(0.1), 0.1) == list(range(6))
    assert len(pick(grid(0.9), 0.9)) == 16


def test_picks_are_distinct_and_never_empty():
    assert pick([0.0], 1 / 60) == [0]
    t = grid(1.2, fps=8)  # a low frame rate: several wanted times share a frame
    got = pick(t, 1.2)
    assert got == sorted(set(got)) and got
