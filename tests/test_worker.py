"""The real process, started the way Docker starts it."""

import signal
import subprocess
from collections.abc import Callable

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
