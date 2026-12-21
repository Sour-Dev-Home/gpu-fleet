"""ADR 0130: a worker leases another agent job only while free memory, less the reserve and the unreached peaks of the
jobs it already runs, covers the next job's predicted peak, and only below the ceiling."""

import json
import logging
from pathlib import Path

import pytest
from fleet_worker.agent import admission
from fleet_worker.agent.admission import AGENT_TREE_MB, Admission
from fleet_worker.agent.profile import Profile, load_profiles_from_bytes

COSTS = {
    "steps": {"heavy": {"cost_mb": 5000}, "light": {"cost_mb": 1000}},
    "machines": {"box": {"heavy": 4000}},
}


def profile(name="demo", peak_step="heavy"):
    return Profile(name, Path("r"), Path("w"), Path("c"), peak_step=peak_step)


class Free:
    """The injected free-memory read."""

    def __init__(self, mb):
        self.mb = mb

    def __call__(self):
        return self.mb


def make(free_mb, *, max_jobs=3, reserve=4096, profiles=None, machine="box"):
    free = Free(free_mb)
    profiles = profiles or {"demo": profile()}
    return Admission(lambda: profiles, max_jobs=max_jobs, reserve_mb=reserve, free=free,
                     costs=COSTS, machine=machine), free  # fmt: skip


NEED = 4000 + AGENT_TREE_MB  # the machine's own number plus the agent tree


def test_the_predicted_peak_is_the_peak_step_cost_plus_the_agent_tree():
    a, _ = make(0)
    assert a.peak_mb(profile()) == NEED
    assert (
        a.peak_mb(profile(peak_step="light")) == 1000 + AGENT_TREE_MB
    )  # no entry for the box: the top level
    assert (
        make(0, machine="other")[0].peak_mb(profile()) == 5000 + AGENT_TREE_MB
    )  # the highest known
    assert a.peak_mb(profile(peak_step=None)) == AGENT_TREE_MB


def test_an_unknown_step_counts_the_tree_only():
    a, _ = make(0)
    assert a.peak_mb(profile(peak_step="nope")) == AGENT_TREE_MB


def test_admits_at_the_exact_limit_and_holds_one_megabyte_below():
    assert make(4096 + NEED)[0].admit() is True
    assert make(4096 + NEED - 1)[0].admit() is False


def test_the_reserve_is_subtracted():
    assert make(NEED + 1000, reserve=1000)[0].admit() is True
    assert make(NEED + 1000, reserve=1001)[0].admit() is False


def test_a_running_jobs_unreached_peak_is_held_back():
    a, free = make(20000)
    a.begin("j1")  # the next job's biggest possible peak
    assert a.unreached_mb() == NEED
    free.mb = 4096 + 2 * NEED
    assert a.admit() is True  # room for the second one too
    free.mb = 4096 + 2 * NEED - 1
    assert a.admit() is False  # j1 is still counted in full: free memory does not show it yet


def test_a_peak_is_dropped_once_the_checks_have_run():
    a, _ = make(4096 + NEED)  # room for exactly one more job
    a.begin("j1")
    assert a.admit() is False  # j1's cost is held
    a.reached("j1")
    assert a.unreached_mb() == 0
    assert a.admit() is True  # free memory now shows j1, so its cost is not subtracted again


def test_the_profiles_own_peak_replaces_the_biggest_guess():
    profiles = {"big": profile("big"), "small": profile("small", peak_step="light")}
    a, _ = make(20000, profiles=profiles)
    a.begin("j1")
    assert a.unreached_mb() == NEED  # not yet known: the biggest
    a.set_peak("j1", a.peak_mb(profiles["small"]))
    assert a.unreached_mb() == 1000 + AGENT_TREE_MB


def test_set_peak_does_not_bring_a_reached_job_back():
    a, _ = make(20000)
    a.begin("j1")
    a.reached("j1")
    a.set_peak("j1", 9999)
    assert a.unreached_mb() == 0


def test_a_finished_job_is_forgotten():
    a, _ = make(20000)
    a.begin("j1")
    a.end("j1")
    assert (a.running(), a.unreached_mb()) == (0, 0)
    a.end("j1")  # twice is harmless


def test_the_ceiling_holds_whatever_the_memory():
    a, _ = make(10**6, max_jobs=2)
    a.begin("j1")
    assert a.admit() is True
    a.begin("j2")
    assert a.admit() is False
    a.reached("j1")
    a.reached("j2")
    assert a.admit() is False  # reached or not, two are running
    a.end("j1")
    assert a.admit() is True


def test_one_info_line_per_change_of_state(caplog):
    a, free = make(0)
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            a.admit()
        free.mb = 10**6
        a.admit()
        a.admit()
        free.mb = 0
        a.admit()
    lines = [r.getMessage() for r in caplog.records]
    assert [ln.split(":")[0] for ln in lines] == ["holding", "admitting", "holding"]
    assert "0 MB free, needs" in lines[0] and str(NEED) in lines[0]


def test_an_unreadable_free_memory_holds(caplog):
    def broken():
        raise OSError("no reading")

    a = Admission(lambda: {"demo": profile()}, free=broken, costs=COSTS, machine="box")
    assert a.admit() is False


def capped(profiles, costs=COSTS, max_jobs=3):
    return Admission(lambda: profiles, max_jobs=max_jobs, reserve_mb=0, free=lambda: 10**6,
                     costs=costs, machine="box")  # fmt: skip


@pytest.mark.parametrize(
    ("profiles", "costs", "why"),
    [
        ({"demo": profile(peak_step=None)}, COSTS, "no peak_step"),
        ({"demo": profile(peak_step="nope")}, COSTS, "not in the step costs"),
        ({"demo": profile()}, {}, "missing or empty"),
        (
            {"a": profile("a"), "b": profile("b", peak_step=None)},
            COSTS,
            "profile b has no peak_step",
        ),
    ],
)
def test_an_unmeasured_profile_or_costs_file_runs_one_job_at_a_time(profiles, costs, why, caplog):
    a = capped(profiles, costs)
    with caplog.at_level(logging.WARNING):
        assert a.admit() is True  # the first one is fine
        a.begin("j1")
        assert a.admit() is False  # the second is not, whatever the memory
        a.admit()
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warned) == 1 and why in warned[0] and "one agent job at a time" in warned[0]


def test_a_measured_profile_keeps_the_full_ceiling():
    a = capped({"demo": profile()})
    a.begin("j1")
    a.begin("j2")
    assert a.admit() is True
    a.begin("j3")
    assert a.admit() is False  # the ceiling of 3, not the cut to 1


def test_a_worker_that_could_never_admit_warns_at_start(caplog):
    a = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=lambda: 0, costs=COSTS,
                  machine="box", total=lambda: 4096 + NEED - 1)  # fmt: skip
    with caplog.at_level(logging.WARNING):
        a.check_start()
    assert "could never admit" in caplog.text
    caplog.clear()
    b = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=lambda: 0, costs=COSTS,
                  machine="box", total=lambda: 4096 + NEED)  # fmt: skip
    with caplog.at_level(logging.WARNING):
        b.check_start()
    assert caplog.text == ""


def test_a_hold_with_nothing_running_becomes_a_warning_after_ten_minutes(caplog):
    now = [0.0]
    a = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=lambda: 0, costs=COSTS,
                  machine="box", clock=lambda: now[0])  # fmt: skip
    with caplog.at_level(logging.INFO):
        a.admit()
        now[0] = 599
        a.admit()
        assert [r for r in caplog.records if r.levelno == logging.WARNING] == []
        now[0] = 600
        a.admit()
        a.admit()
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warned) == 1 and "10 minutes" in warned[0] and "no agent job running" in warned[0]


def test_a_hold_while_a_job_runs_is_never_that_warning(caplog):
    now = [0.0]
    a = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=lambda: 0, costs=COSTS,
                  machine="box", clock=lambda: now[0])  # fmt: skip
    a.begin("j1")
    with caplog.at_level(logging.INFO):
        a.admit()
        now[0] = 10_000
        a.admit()
    assert [r for r in caplog.records if r.levelno == logging.WARNING] == []


def test_a_resume_holds_the_peak_again_until_the_checks_have_run_again():
    a, _ = make(10**6)
    a.begin("j1")
    a.set_peak("j1", 700)
    a.reached("j1")
    assert a.unreached_mb() == 0
    a.unreach("j1")  # the session is resumed to fix a failed check: the checks run again
    assert a.unreached_mb() == 700
    a.reached("j1")
    assert a.unreached_mb() == 0


def test_unreach_of_an_unknown_job_does_nothing():
    a, _ = make(10**6)
    a.unreach("nope")
    assert a.running() == 0


def test_the_free_read_works_here():
    assert admission.free_mb() > 0


def test_the_reserve_comes_from_the_environment():
    assert admission.reserve_mb({}) == 4096
    assert admission.reserve_mb({"FLEET_GATE_RESERVE_GB": "1.5"}) == 1536
    with pytest.raises(SystemExit):
        admission.reserve_mb({"FLEET_GATE_RESERVE_GB": "lots"})


def test_the_cost_lookup_matches_the_gates():
    assert admission.step_cost(COSTS, "heavy", "BOX") == 4000
    assert admission.step_cost(COSTS, "heavy", "other") == 5000
    assert admission.step_cost(COSTS, "light", "box") == 1000
    assert admission.step_cost(COSTS, "zzz", "box") is None
    assert admission.step_cost({"steps": {"a": {"cost_mb": 3}}}, "a", "x") == 3


def test_the_repos_step_costs_file_is_found_and_has_the_laptop_number():
    doc = admission.load_costs({})
    assert (
        admission.step_cost(doc, "mod-check-full", "laptop") == 4000
    )  # 2026-12-20 two-job measurement


def test_a_missing_costs_file_warns_and_gives_an_empty_document(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        assert admission.load_costs({"FLEET_STEP_COSTS": str(tmp_path / "nope.json")}) == {}
    assert "unreadable" in caplog.text


def test_costs_are_read_from_fleet_step_costs(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(COSTS), encoding="utf-8")
    assert admission.load_costs({"FLEET_STEP_COSTS": str(p)}) == COSTS


def test_a_profile_may_name_its_peak_step():
    raw = {"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c",
                                 "peak_step": "mod-check-full"}}}  # fmt: skip
    assert load_profiles_from_bytes(json.dumps(raw).encode())["demo"].peak_step == "mod-check-full"
    raw["profiles"]["demo"].pop("peak_step")
    assert load_profiles_from_bytes(json.dumps(raw).encode())["demo"].peak_step is None


@pytest.mark.parametrize("bad", ["Has Space", 5, "", "-x"])
def test_a_bad_peak_step_is_refused(bad):
    from fleet_worker.agent.profile import BadProfiles

    raw = {
        "profiles": {
            "demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "peak_step": bad}
        }
    }
    with pytest.raises(BadProfiles):
        load_profiles_from_bytes(json.dumps(raw).encode())


# ---- ADR 0137: hold only the part of a peak that free memory does not show ----

PEAK = NEED  # 4250: the laptop trial's per-job peak


def with_in_use(measure, free_mb=16594):
    """Two jobs running before their checks, each holding PEAK; `measure(job_id)` is the injected tree read."""
    a = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=Free(free_mb), costs=COSTS,
                  machine="box", in_use=measure)  # fmt: skip
    for j in ("j1", "j2"):
        a.begin(j)
        a.set_peak(j, PEAK)
    return a


def test_the_01_00_07_case_is_admitted_when_the_trees_are_subtracted():
    a = with_in_use(lambda job: 1600)
    assert a.next_peak_mb() == 4250
    assert a.admit() is True  # 16594 - 4096 - 2 * (4250 - 1600) = 7198 >= 4250


def test_the_same_case_holds_when_the_trees_cannot_be_read(caplog):
    caplog.set_level(logging.INFO)
    assert with_in_use(lambda job: None).admit() is False  # 16594 - 4096 - 8500 = 3998 < 4250
    assert "8500 MB peak, 0 MB already in use, 8500 MB held for 2 running jobs" in caplog.text


def test_a_failing_read_holds_the_full_peak():
    def boom(job):
        raise OSError("no")

    assert with_in_use(boom).admit() is False


def test_an_in_use_above_the_peak_floors_the_hold_at_zero(caplog):
    caplog.set_level(logging.INFO)
    assert (
        with_in_use(lambda job: 99999, free_mb=4096 + NEED - 1).admit() is False
    )  # 1 MB short, none held
    assert "0 MB held for 2 running jobs" in caplog.text
    assert with_in_use(lambda job: 99999, free_mb=4096 + NEED).admit() is True


def test_a_reached_job_is_not_measured():
    asked = []
    a = with_in_use(lambda job: asked.append(job) or 1600)
    a.reached("j1")
    a.admit()
    assert asked == ["j2"]


def test_a_process_that_exits_between_the_reads_does_not_loosen_admission():
    # free memory is read before and after the trees; the lower one counts. Here the tree is read as 1600 MB in use,
    # then exits: the second free read shows it freed. Subtracting it twice (in use, and in free) would admit.
    state = {"measured": False}

    def measure(job):
        state["measured"] = True
        return 1600

    def free():
        return (
            16594 + 3000 if state["measured"] else 16594 - 3000
        )  # 13594: 13594 - 4096 - 5300 = 4198 < 4250

    a = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=free, costs=COSTS, machine="box",
                  in_use=measure)  # fmt: skip
    for j in ("j1", "j2"):
        a.begin(j)
        a.set_peak(j, PEAK)
    assert a.admit() is False


def test_at_the_ceiling_nothing_is_measured_and_free_memory_is_not_read():
    asked, read = [], []
    a = Admission(lambda: {"demo": profile()}, max_jobs=2, reserve_mb=4096,
                  free=lambda: read.append(1) or 99999, costs=COSTS, machine="box",
                  in_use=lambda job: asked.append(job) or 1600)  # fmt: skip
    for j in ("j1", "j2"):
        a.begin(j)
        a.set_peak(j, PEAK)
    assert a.admit() is False
    assert asked == [] and read == []


def test_all_the_jobs_are_measured_in_one_pass():
    calls = []

    def many(ids):
        calls.append(sorted(ids))
        return dict.fromkeys(ids, 1600)

    a = Admission(lambda: {"demo": profile()}, reserve_mb=4096, free=Free(16594), costs=COSTS, machine="box",
                  in_use_many=many)  # fmt: skip
    for j in ("j1", "j2"):
        a.begin(j)
        a.set_peak(j, PEAK)
    assert a.admit() is True
    assert calls == [["j1", "j2"]]
