import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from rows import add_event
from waiting import wait_until

from support_agent.agent.runs import (
    RunContext,
    answer,
    release_lease,
    renew_lease,
    still_holds,
    take_lease,
)
from support_agent.config import Settings
from support_agent.messages.intake import read_event
from support_agent.policies.store import seed

LEASE = 30
SETTINGS = Settings("", "", webhook_limit_seconds=10)


@pytest.fixture(autouse=True)
def policies(pool: ConnectionPool) -> Iterator[None]:
    with pool.connection() as conn:
        seed(conn)
    yield


def take(conn: psycopg.Connection, event_id: int) -> RunContext | None:
    return take_lease(conn, read_event(conn, event_id), LEASE)


def end_leases(conn: psycopg.Connection) -> None:
    """What time does after a crash."""
    conn.execute("update customers set run_lease_until = now() - interval '1 second'")


def finish(conn: psycopg.Connection, ctx: RunContext) -> None:
    """What the end of a run does, in one transaction."""
    assert still_holds(conn, ctx)
    conn.execute(
        "update events set state = 'done', reply = 'done by ' || %s where id = %s",
        [str(ctx.owner), ctx.run_event],
    )
    assert release_lease(conn, ctx)


def test_the_context_comes_from_the_event(conn: psycopg.Connection) -> None:
    event = add_event(conn, "aurora", seq=2)
    ctx = take(conn, event)
    assert ctx is not None
    assert (ctx.run_event, ctx.tenant, ctx.phone) == (event, "aurora", "+8801711000001")
    assert (ctx.policy.tenant, ctx.policy.version) == ("aurora", 2)
    assert (ctx.has_gap, ctx.is_late) == (True, False)
    assert read_event(conn, event).policy_version == 2
    assert "01711000001" not in repr(ctx)


def test_a_second_message_waits_until_the_first_is_finished(
    conn: psycopg.Connection,
) -> None:
    first, second = add_event(conn, event_id="e1"), add_event(conn, event_id="e2")
    ctx = take(conn, first)
    assert ctx is not None
    assert take(conn, second) is None
    finish(conn, ctx)
    assert take(conn, second) is not None


@pytest.mark.parametrize("other", [{"tenant": "bytekart"}, {"phone": "+8801711000002"}])
def test_other_customers_do_not_wait(
    conn: psycopg.Connection, other: dict[str, str]
) -> None:
    assert take(conn, add_event(conn))
    assert take(conn, add_event(conn, **{"event_id": "e2"} | other))


def test_the_same_event_has_one_owner_until_the_lease_ends(
    conn: psycopg.Connection,
) -> None:
    event = add_event(conn)
    slow = take(conn, event)
    assert slow is not None
    assert take(conn, event) is None

    end_leases(conn)
    assert still_holds(conn, slow)  # late, but nobody took over
    new = take(conn, event)
    assert new is not None

    # Both work on the same event, and only the new one may change anything
    assert slow.run_event == new.run_event
    assert not still_holds(conn, slow)
    assert not renew_lease(conn, slow, LEASE)
    assert not release_lease(conn, slow)
    assert still_holds(conn, new)


def test_a_renewed_lease_cannot_be_taken(conn: psycopg.Connection) -> None:
    event = add_event(conn)
    ctx = take(conn, event)
    assert ctx is not None
    end_leases(conn)
    assert renew_lease(conn, ctx, LEASE)
    assert take(conn, event) is None


def test_a_crashed_run_is_finished_before_another_message(
    conn: psycopg.Connection,
) -> None:
    crashed, next_one = add_event(conn, event_id="e1"), add_event(conn, event_id="e2")
    assert take(conn, crashed)
    end_leases(conn)
    assert take(conn, next_one) is None
    ctx = take(conn, crashed)
    assert ctx is not None
    finish(conn, ctx)
    assert take(conn, next_one)


@pytest.mark.parametrize("state", ["done", "waiting"])
def test_an_event_with_a_reply_is_not_run_again(
    conn: psycopg.Connection, state: str
) -> None:
    event = add_event(conn)
    seen_before = read_event(conn, event)  # still `received` in our hands
    conn.execute("update events set state = %s, reply = 'x'", [state])
    assert take_lease(conn, seen_before, LEASE) is None


def test_a_continued_run_keeps_its_policy(conn: psycopg.Connection) -> None:
    event = add_event(conn)
    assert take(conn, event)
    conn.execute(
        "insert into policies (tenant, version, effective_from, body, created_by)"
        " values ('aurora', 3, '2026-12-20T00:00:00+06:00', 'new', 'Rahim')"
    )
    end_leases(conn)
    continued = take(conn, event)
    assert continued is not None and continued.policy.version == 2
    # A message that starts now gets the new version
    fresh = take(conn, add_event(conn, event_id="e2", phone="+8801711000002"))
    assert fresh is not None and fresh.policy.version == 3


def test_two_at_the_same_moment_get_one_owner(pool: ConnectionPool) -> None:
    """The test holds the customer's row until both wait for it. So neither has seen
    the other's lease when they start."""
    with pool.connection() as conn:
        event = add_event(conn)
        conn.execute(
            "insert into customers (tenant, phone) values ('aurora', '+8801711000001')"
        )

    def try_to_take() -> RunContext | None:
        with pool.connection() as conn:
            return take(conn, event)

    def both_wait() -> bool:
        with pool.connection() as conn:
            [waiting] = conn.execute(
                "select count(*) from pg_stat_activity"
                " where datname = current_database() and wait_event_type = 'Lock'"
            ).fetchone()
        return waiting == 2

    with ThreadPoolExecutor(2) as threads:
        with pool.connection() as conn:
            conn.execute("select 1 from customers for update")
            tries = [threads.submit(try_to_take) for _ in range(2)]
            wait_until(both_wait)
        results = [one.result(timeout=10) for one in tries]
    assert results.count(None) == 1


def test_the_same_event_sent_twice_at_once_runs_once(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        event = add_event(conn)
    runs: list[RunContext] = []
    started, go_on = threading.Event(), threading.Event()

    def run(ctx: RunContext) -> None:
        runs.append(ctx)
        started.set()
        assert go_on.wait(timeout=10)
        with pool.connection() as conn:
            finish(conn, ctx)

    with ThreadPoolExecutor(2) as threads:
        first = threads.submit(answer, pool, event, run, SETTINGS)
        assert started.wait(timeout=10)
        second = threads.submit(answer, pool, event, run, SETTINGS)
        go_on.set()
        replies = {first.result(timeout=15).reply, second.result(timeout=15).reply}
    assert len(runs) == 1
    assert replies == {f"done by {runs[0].owner}"}


def test_at_the_time_limit_the_event_has_no_reply_yet(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        event = add_event(conn)
        assert take(conn, event)  # somebody else works on it, for longer than we wait

    def never(_: RunContext) -> None:
        raise AssertionError("it has another owner")

    short = Settings("", "", webhook_limit_seconds=0.3)
    result = answer(pool, event, never, short)
    assert (result.state, result.reply) == ("received", None)


def test_sending_a_crashed_event_again_finishes_it(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        event = add_event(conn)
        assert take(conn, event)
        end_leases(conn)

    def run(ctx: RunContext) -> None:
        with pool.connection() as conn:
            finish(conn, ctx)

    assert answer(pool, event, run, SETTINGS).state == "done"
