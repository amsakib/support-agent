"""The real process, started the way Docker starts it."""

import signal
import subprocess
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from fake_provider import FakeProvider, Step
from psycopg_pool import ConnectionPool
from rows import approved_refund
from waiting import wait_until

StartWorker = Callable[..., subprocess.Popen]


def states_of_all(pool: ConnectionPool) -> list[str]:
    with pool.connection() as conn:
        rows = conn.execute("select state from refunds order by id").fetchall()
    return [state for (state,) in rows]


def test_it_pays_and_says_that_it_is_alive(
    pool: ConnectionPool, provider: FakeProvider, start_worker: StartWorker
) -> None:
    approved_refund(pool)
    worker = start_worker()
    wait_until(lambda: states_of_all(pool) == ["paid"])
    assert len(provider.refunds) == 1
    with pool.connection() as conn:
        alive = conn.execute(
            "select name, seen_at > now() - interval '10 seconds' from worker_status"
        ).fetchall()
    assert alive == [("worker", True)]

    worker.send_signal(signal.SIGTERM)
    assert worker.wait(timeout=10) == 0


def test_a_stop_signal_finishes_the_refund_in_progress_and_starts_no_other(
    pool: ConnectionPool, provider: FakeProvider, start_worker: StartWorker
) -> None:
    approved_refund(pool, "ORD-1")
    approved_refund(pool, "ORD-2")
    provider.send_script = [Step.HOLD]
    worker = start_worker()
    assert provider.money_moved.wait(timeout=15)

    worker.send_signal(signal.SIGTERM)
    provider.release()
    assert worker.wait(timeout=10) == 0
    assert states_of_all(pool) == ["paid", "approved"]


def test_a_provider_that_is_down_is_one_alert(
    pool: ConnectionPool, start_worker: StartWorker
) -> None:
    """All attempts fail, so a person must look. The worker checks many times, and still
    it is one alert. It ends when the refund is settled."""
    refund = approved_refund(pool)
    start_worker(
        payment_url="http://127.0.0.1:1",  # nobody listens there
        refund_first_wait_seconds=0.01,
        refund_longest_wait_seconds=0.01,
        alert_check_seconds=0.01,
    )
    wait_until(lambda: states_of_all(pool) == ["unresolved"])
    wait_until(lambda: alerts_of(pool) == [("aurora", "unresolved", True)])
    seen = last_seen(pool)
    wait_until(lambda: last_seen(pool) > seen + timedelta(seconds=2))
    assert alerts_of(pool) == [("aurora", "unresolved", True)]

    with pool.connection() as conn:
        conn.execute("update refunds set state = 'settled' where id = %s", [refund])
    wait_until(lambda: alerts_of(pool) == [("aurora", "unresolved", False)])


def test_a_broken_alert_check_does_not_stop_the_refunds(
    pool: ConnectionPool, provider: FakeProvider, start_worker: StartWorker
) -> None:
    with pool.connection() as conn:
        conn.execute("alter table alerts rename to alerts_away")
    try:
        worker = start_worker(alert_check_seconds=0.01)
        wait_until(lambda: last_seen(pool) is not None)
        seen = last_seen(pool)
        wait_until(lambda: last_seen(pool) > seen + timedelta(seconds=1))
        approved_refund(pool)  # after many failed checks
        wait_until(lambda: states_of_all(pool) == ["paid"])
        assert worker.poll() is None
    finally:
        with pool.connection() as conn:
            conn.execute("alter table alerts_away rename to alerts")


def alerts_of(pool: ConnectionPool) -> list[tuple[str, str, bool]]:
    """Brand, kind, and whether it is open."""
    with pool.connection() as conn:
        return conn.execute(
            "select tenant, kind, closed_at is null from alerts order by id"
        ).fetchall()


def last_seen(pool: ConnectionPool) -> Any:
    with pool.connection() as conn:
        row = conn.execute("select seen_at from worker_status").fetchone()
    return row[0] if row else None
