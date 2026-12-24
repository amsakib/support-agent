"""A worker dies at each point in the table of docs/design/04-refunds.md.

Every test ends the same way: our row is `paid`, and the provider has one refund.

A real process is killed where a signal from outside can hit the right moment. The
other moments last microseconds, so those tests build what a dead worker leaves
behind and start a new one. The production code has no hooks for crashing.
"""

import subprocess
from collections.abc import Callable

import pytest
from fake_provider import FakeProvider, Step
from psycopg_pool import ConnectionPool
from rows import approved_refund
from waiting import wait_until

from support_agent.refunds.payments import Outcome, PaymentClient
from support_agent.refunds.sending import claim_due

StartWorker = Callable[..., subprocess.Popen]

# Short, so that a test does not wait a minute for a dead worker's lease
FAST = {
    "payment_timeout_seconds": 1.5,
    "payment_check_timeout_seconds": 0.4,
    "refund_lease_seconds": 2,
    "refund_first_wait_seconds": 0.05,
}
DEAD_WORKERS_LEASE = 0.3


def outcomes(pool: ConnectionPool) -> list[str]:
    with pool.connection() as conn:
        rows = conn.execute("select outcome from refund_attempts order by id")
        return [outcome for (outcome,) in rows]


def leave_as_sending(pool: ConnectionPool, refund_id: int) -> None:
    """What the database holds from just before the call until the answer is saved."""
    with pool.connection() as conn:
        conn.execute(
            "update refunds set state = 'sending', attempts = 1,"
            " lease_until = now() + make_interval(secs => %s) where id = %s",
            [DEAD_WORKERS_LEASE, refund_id],
        )
        conn.execute(
            "insert into refund_attempts (refund_id, started_at, outcome)"
            " values (%s, now(), 'started')",
            [refund_id],
        )


def assert_paid_once(pool: ConnectionPool, provider: FakeProvider) -> None:
    def state() -> tuple[str, str | None]:
        with pool.connection() as conn:
            return conn.execute(
                "select state, provider_refund_id from refunds"
            ).fetchone()

    wait_until(lambda: state()[0] not in ("approved", "sending"))
    [refund] = provider.refunds
    assert state() == ("paid", refund["refund_id"])


def test_killed_before_sending_is_saved(
    pool: ConnectionPool, provider: FakeProvider, start_worker: StartWorker
) -> None:
    approved_refund(pool)
    with pool.connection() as conn:
        assert claim_due(conn, DEAD_WORKERS_LEASE)  # and then it died

    start_worker(**FAST)
    assert_paid_once(pool, provider)
    assert provider.finds == 0  # no attempt was saved, so there is nothing to ask


def test_killed_after_sending_is_saved_but_before_the_call(
    pool: ConnectionPool, provider: FakeProvider, start_worker: StartWorker
) -> None:
    leave_as_sending(pool, approved_refund(pool))

    start_worker(**FAST)
    assert_paid_once(pool, provider)
    assert provider.finds == 1  # it asked, got "nothing", and only then sent
    assert outcomes(pool) == ["started", "paid"]


@pytest.mark.parametrize("listed", [True, False])
def test_killed_while_the_provider_is_slow(
    pool: ConnectionPool,
    provider: FakeProvider,
    start_worker: StartWorker,
    listed: bool,
) -> None:
    """The money has moved, and the only process that knows about it is killed. In
    the second case the provider does not list the payment yet, so the new worker
    sends again, and the key is what stops a second payment."""
    approved_refund(pool)
    provider.send_script = [Step.HOLD]
    if not listed:
        provider.find_script = [Step.HIDE]
    worker = start_worker(**FAST)
    assert provider.money_moved.wait(timeout=15)
    worker.kill()  # SIGKILL: no handler, no cleanup
    worker.wait()
    assert outcomes(pool) == ["started"]  # it really died in the middle of the call

    start_worker(**FAST)
    assert_paid_once(pool, provider)
    assert len(provider.sent) == (1 if listed else 2)


def test_killed_after_the_answer_but_before_paid_is_saved(
    pool: ConnectionPool, provider: FakeProvider, start_worker: StartWorker
) -> None:
    leave_as_sending(pool, approved_refund(pool))
    answer = PaymentClient(provider.url).send("aurora", "ORD-1", 1500)
    assert answer.outcome == Outcome.PAID  # and then it died

    start_worker(**FAST)
    assert_paid_once(pool, provider)
    assert len(provider.sent) == 1
