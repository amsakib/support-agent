"""One refund, from approved to paid or unresolved, whatever the provider does.

The waits are zero here, so `send_until_idle` finishes a refund without sleeping.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
from conftest import TEST_URL
from fake_provider import FakeProvider, Step
from psycopg_pool import ConnectionPool
from rows import add_event, add_order

from support_agent.config import Settings
from support_agent.db.pool import create_pool
from support_agent.refunds import states
from support_agent.refunds.payments import Attempt, PaymentClient, ProviderRefund
from support_agent.refunds.sending import claim_due, send_one, wait_after

SETTINGS = Settings(
    database_url="not used",
    payment_url="not used",
    payment_timeout_seconds=0.2,
    payment_check_timeout_seconds=0.2,
    refund_lease_seconds=30,
    refund_first_wait_seconds=0,
)


@pytest.fixture
def client(provider: FakeProvider) -> PaymentClient:
    return PaymentClient(provider.url, send_timeout=0.2, find_timeout=0.2)


def approved_refund(pool: ConnectionPool, order_id: str = "ORD-1") -> int:
    with pool.connection() as conn:
        refund = states.create_refund(
            conn,
            add_order(conn, 1500, order_id=order_id),
            reason="cancelled",
            event=add_event(conn, event_id=order_id),
            policy_version=1,
            automatic=True,
            photo_required=False,
        )
    assert refund.state == "approved"
    return refund.id


def send_until_idle(pool: ConnectionPool, client: PaymentClient) -> None:
    for _ in range(30):
        if not send_one(pool, client, SETTINGS):
            return
    raise AssertionError("the refund never comes to an end")


def state_of(pool: ConnectionPool, refund_id: int) -> tuple[str, int]:
    with pool.connection() as conn:
        return conn.execute(
            "select state, attempts from refunds where id = %s", [refund_id]
        ).fetchone()


def outcomes(pool: ConnectionPool) -> list[str]:
    with pool.connection() as conn:
        rows = conn.execute("select outcome from refund_attempts order by id")
        return [outcome for (outcome,) in rows]


def last_audit(pool: ConnectionPool) -> tuple[str, str]:
    with pool.connection() as conn:
        return conn.execute(
            "select decision, inputs ->> 'why' from audit_log order by id desc limit 1"
        ).fetchone()


# What happens after each answer


def test_nothing_to_do(pool: ConnectionPool, client: PaymentClient) -> None:
    assert send_one(pool, client, SETTINGS) is False


def test_a_paid_refund(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    send_until_idle(pool, client)

    assert state_of(pool, refund_id) == ("paid", 1)
    assert outcomes(pool) == ["paid"]
    assert last_audit(pool) == ("refund_paid", "answer")
    assert provider.finds == 0  # nothing earlier to ask about
    with pool.connection() as conn:
        saved = conn.execute("select provider_refund_id from refunds").fetchone()
    assert saved == (provider.refunds[0]["refund_id"],)


def test_errors_are_retried(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [429, 500]
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("paid", 3)
    assert outcomes(pool) == ["rate_limited", "failed", "paid"]
    assert len(provider.refunds) == 1


@pytest.mark.parametrize("step", [Step.HOLD, Step.DROP, Step.GARBLE])
def test_an_unknown_attempt_that_paid_is_found_not_sent_again(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider, step: Step
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [step]
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("paid", 1)
    assert last_audit(pool) == ("refund_paid", "found at provider")
    assert outcomes(pool) == ["unknown"]
    assert len(provider.sent) == 1


def test_a_500_after_a_timeout_does_not_mean_unpaid(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    """The trap in the design. "Nothing refunded" is only true for attempt 2."""
    refund_id = approved_refund(pool)
    provider.send_script = [Step.HOLD, 500]
    provider.find_script = [Step.HIDE]  # the payment is not listed yet
    send_until_idle(pool, client)
    assert outcomes(pool) == ["unknown", "failed"]
    assert provider.finds == 2  # it asked again, although the last answer was a 500
    assert state_of(pool, refund_id) == ("paid", 2)
    assert len(provider.refunds) == 1


def test_a_retry_after_an_unlisted_payment_is_stopped_by_the_key(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [Step.DROP]
    provider.find_script = [Step.HIDE]
    send_until_idle(pool, client)
    assert outcomes(pool) == ["unknown", "paid"]
    assert state_of(pool, refund_id) == ("paid", 2)
    assert len(provider.sent) == 2
    assert len(provider.refunds) == 1


@pytest.mark.parametrize(("status", "why"), [(409, "conflict"), (400, "bad_request")])
def test_a_refused_request_goes_to_a_human_at_once(
    pool: ConnectionPool,
    client: PaymentClient,
    provider: FakeProvider,
    status: int,
    why: str,
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [status]
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("unresolved", 1)
    assert outcomes(pool) == [why]
    assert last_audit(pool) == ("refund_unresolved", why)


# The limit of 8


def test_eight_failures_go_to_a_human(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [500] * 20
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("unresolved", 8)
    assert outcomes(pool) == ["failed"] * 8
    assert len(provider.sent) == 8


def test_an_eighth_call_that_paid_without_an_answer_is_found(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [500] * 7 + [Step.DROP]
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("paid", 8)


def test_failed_checks_count_and_never_lead_to_sending(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [Step.DROP]
    provider.find_script = [500] * 20
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("unresolved", 8)
    assert len(provider.sent) == 1


def test_a_recheck_asks_before_it_sends(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [Step.DROP]
    provider.find_script = [500] * 8
    send_until_idle(pool, client)

    with pool.connection() as conn:
        states.recheck(conn, refund_id, by="Rahim", tenants=["aurora"])
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("paid", 0)
    assert len(provider.sent) == 1


# When the provider disagrees


@pytest.mark.parametrize("paid", [[500], [1500, 1500]])
def test_a_provider_with_other_records_goes_to_a_human(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider, paid: list[int]
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [502]
    provider.refunds += [
        {
            "tenant": "aurora",
            "order_id": "ORD-1",
            "amount_bdt": amount,
            "refund_id": f"old-{number}",
        }
        for number, amount in enumerate(paid)
    ]
    send_until_idle(pool, client)
    assert state_of(pool, refund_id) == ("unresolved", 1)
    amounts = ", ".join(map(str, paid))
    assert last_audit(pool) == ("refund_unresolved", f"provider has BDT {amounts}")
    assert len(provider.sent) == 1


# Leases and more than one worker


def test_only_approved_refunds_are_sent(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    for state in ("needs_approval", "rejected", "paid", "unresolved"):
        with pool.connection() as conn:
            conn.execute("update refunds set state = %s", [state])
        assert send_one(pool, client, SETTINGS) is False
        assert state_of(pool, refund_id) == (state, 0)
    assert provider.sent == []


def test_a_claimed_refund_is_free_again_when_the_lease_ends(
    pool: ConnectionPool,
) -> None:
    approved_refund(pool)
    with pool.connection() as conn:
        assert claim_due(conn, 30) is not None
    with pool.connection() as conn:
        assert claim_due(conn, 30) is None
        conn.execute("update refunds set lease_until = now()")
    with pool.connection() as conn:
        assert claim_due(conn, 30) is not None


def test_a_retry_waits(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    approved_refund(pool)
    provider.send_script = [500]
    slow = replace(SETTINGS, refund_first_wait_seconds=30)
    assert send_one(pool, client, slow) is True
    assert send_one(pool, client, slow) is False


def test_the_waits_double_up_to_thirty_seconds() -> None:
    settings = Settings("not used", "not used")
    waits = [wait_after(attempts, settings) for attempts in range(1, 9)]
    assert waits == [1, 2, 4, 8, 16, 30, 30, 30]


def test_four_workers_share_the_work(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refunds = [approved_refund(pool, f"ORD-{number}") for number in range(12)]
    provider.send_script = [500, Step.DROP, 429, Step.DROP]
    start_together = Barrier(4)

    def work(_: int) -> None:
        start_together.wait()
        send_until_idle(pool, client)

    with ThreadPoolExecutor(4) as threads:
        list(threads.map(work, range(4), timeout=30))
    # A worker may stop while another still holds a refund, so finish what is left
    send_until_idle(pool, client)

    assert {state_of(pool, refund_id)[0] for refund_id in refunds} == {"paid"}
    paid_orders = [refund["order_id"] for refund in provider.refunds]
    assert sorted(paid_orders) == sorted(f"ORD-{number}" for number in range(12))


class Interrupted(PaymentClient):
    """Runs something in the middle of a call, then behaves normally."""

    def __init__(
        self,
        url: str,
        *,
        during_send: Callable[[], None] = lambda: None,
        during_find: Callable[[], None] = lambda: None,
    ) -> None:
        super().__init__(url, send_timeout=0.2, find_timeout=0.2)
        self.during_send = during_send
        self.during_find = during_find

    def send(self, tenant: str, order_id: str, amount_bdt: int) -> Attempt:
        attempt = super().send(tenant, order_id, amount_bdt)
        self.during_send()
        return attempt

    def find(self, tenant: str, order_id: str) -> list[ProviderRefund]:
        found = super().find(tenant, order_id)
        self.during_find()
        return found


def test_a_worker_that_lost_its_lease_during_the_call_changes_nothing(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [500]  # the slow worker's answer. It must not be saved

    def another_worker_takes_over() -> None:
        with pool.connection() as conn:
            conn.execute("update refunds set lease_until = now()")
        send_until_idle(pool, client)

    slow = Interrupted(provider.url, during_send=another_worker_takes_over)
    assert send_one(pool, slow, SETTINGS) is True

    assert state_of(pool, refund_id) == ("paid", 2)
    assert outcomes(pool) == ["started", "paid"]
    assert last_audit(pool) == ("refund_paid", "answer")
    assert len(provider.refunds) == 1


def test_a_worker_that_lost_its_lease_during_the_check_does_not_send(
    pool: ConnectionPool, client: PaymentClient, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [502]
    send_one(pool, client, SETTINGS)  # unknown, so the next step is a check

    def another_worker_takes_over() -> None:
        with pool.connection() as conn:
            conn.execute("update refunds set lease_until = now()")
        send_until_idle(pool, client)

    slow = Interrupted(provider.url, during_find=another_worker_takes_over)
    assert send_one(pool, slow, SETTINGS) is True

    assert state_of(pool, refund_id) == ("paid", 2)
    assert len(provider.sent) == 2  # the 502, and the other worker's. Not a third


def test_no_connection_is_in_use_during_a_call(
    pool: ConnectionPool, provider: FakeProvider
) -> None:
    refund_id = approved_refund(pool)
    provider.send_script = [502]
    calls = []

    with create_pool(TEST_URL, max_size=1) as only_one:

        def take_the_only_connection() -> None:
            with only_one.connection(timeout=1):  # fails if send_one still has it
                calls.append(1)

        checking = Interrupted(
            provider.url,
            during_send=take_the_only_connection,
            during_find=take_the_only_connection,
        )
        send_until_idle(only_one, checking)

    assert len(calls) == 3  # send, check, send
    assert state_of(pool, refund_id) == ("paid", 2)
