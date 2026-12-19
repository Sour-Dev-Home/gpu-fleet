"""ADR 0117: a job's requirements, its pin to one worker and its transport, all decided in the one claim statement."""

import psycopg
from conftest import make_store
from fleet_broker.store import result_key_for
from test_store import OLD_SCHEMA  # the pre-ADR-0012 table with one row, 'old'

NOW = 1_800_000_000.0
GAME = "game:548ddc955c176867"


def add(store, job_id, **kw):
    store.add(job_id, "b" * 64, "claude-sonnet", "agent-v1", data_class="derived", now=NOW, **kw)


def claim(store, holds=(), by="laptop"):
    return store.claim(
        NOW, 60, {"derived"}, {"agent-v1"}, {"claude-sonnet"}, leased_by=by, holds=holds
    )


def test_a_job_with_requirements_goes_only_to_a_worker_that_holds_them_all(db_url):
    s = make_store(db_url)
    add(s, "a", requires=["profile:metaphor", GAME])
    assert claim(s, holds=["profile:metaphor"]) is None
    assert claim(s, holds=["profile:metaphor", "game:0000000000000000"]) is None
    got = claim(s, holds=["profile:metaphor", GAME, "ghidra"])
    assert got is not None and got.job_id == "a"


def test_a_job_without_requirements_goes_to_any_worker(db_url):
    s = make_store(db_url)
    add(s, "a")
    assert claim(s).job_id == "a"


def test_an_empty_requirement_list_is_no_requirement(db_url):
    s = make_store(db_url)
    add(s, "a", requires=[])
    assert claim(s).job_id == "a"


def test_a_pinned_job_goes_only_to_its_worker(db_url):
    s = make_store(db_url)
    add(s, "a", pinned_to="laptop")
    assert claim(s, by="desktop") is None
    assert claim(s, by="laptop").job_id == "a"


def test_claimable_counts_requirements_like_the_claim(db_url):
    s = make_store(db_url)
    add(s, "a", requires=["ghidra"])
    args = (NOW, {"derived"}, {"agent-v1"}, {"claude-sonnet"})
    assert s.claimable(*args) == 0
    assert s.claimable(*args, holds=["ghidra"]) == 1


def test_a_tailnet_claim_says_so_and_others_do_not(db_url):
    s = make_store(db_url)
    add(s, "a", transport="tailnet")
    add(s, "b")
    assert claim(s).transport == "tailnet"
    assert claim(s).transport is None


def test_job_states_and_upload_facts_carry_the_tailnet_facts(db_url):
    s = make_store(db_url)
    add(s, "a", transport="tailnet")
    got = claim(s)
    assert s.upload_facts("a", got.lease_token)["transport"] == "tailnet"
    assert s.declare_result("a", got.lease_token, "c" * 64, 12)
    assert s.complete("a", got.lease_token, result_key_for(s.get("a")), now=NOW, done_by="laptop")
    row = s.job_states(["a"], NOW)["a"]
    assert (row["transport"], row["result_sha256"], row["done_by"]) == (
        "tailnet",
        "c" * 64,
        "laptop",
    )


def test_an_older_database_gains_the_agent_columns(db_url):
    with psycopg.connect(db_url, autocommit=True) as db:
        db.execute(OLD_SCHEMA)
    s = make_store(db_url)
    assert {"transport", "requires", "pinned_to", "serial_group"} <= set(s.get("old"))


def serial_index(db_url) -> list[str]:
    with psycopg.connect(db_url) as db:
        return [r[0] for r in db.execute(
            "SELECT indexdef FROM pg_indexes WHERE tablename = 'jobs' AND indexname = 'jobs_open_serial_idx'"
        )]  # fmt: skip


def test_an_older_database_gains_the_open_serial_group_index_and_migrates_twice_cleanly(db_url):
    # SERIAL_WAITING_SQL runs on every claim: a partial index keeps it to the few open serial jobs
    with psycopg.connect(db_url, autocommit=True) as db:
        db.execute(OLD_SCHEMA)
    s = make_store(db_url)
    s.migrate()  # a second start finds it by name and skips it
    (indexdef,) = serial_index(db_url)
    assert "(serial_group)" in indexdef and "serial_group IS NOT NULL" in indexdef
    assert "'queued'" in indexdef and "'leased'" in indexdef
    assert s.get("old")["state"] == "queued"  # add-only: the old row is untouched
