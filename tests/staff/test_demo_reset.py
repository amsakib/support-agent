"""Back to the client's data. Nothing is paid twice because of it."""

from typing import Any

import pytest
from conftest import TEST_URL, Browser, Serve
from fake_provider import FakeProvider
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool
from rows import sample

from support_agent.agent.fake_model import FakeModel
from support_agent.config import Settings
from support_agent.refunds.payments import PaymentClient
from support_agent.refunds.sending import send_one
from support_agent.staff.add_approver import save
from support_agent.staff.demo_reset import WAIT_SECONDS, Busy, reset

ALL = ("aurora", "bytekart", "greenleaf")


def count(pool: ConnectionPool, table: str) -> int:
    with pool.connection() as conn:
        return conn.execute(f"select count(*) from {table}").fetchone()[0]


def press(client: TestClient, **form: Any) -> Any:
    return client.post("/demo/reset", data={"sure": "true"} | form)


def test_everything_a_visitor_did_is_gone(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Rahim", *ALL)
    for event_id in ("e01", "e11"):
        client.post("/webhook", json=sample(event_id))
    client.post("/policies/aurora", data={"body": "new", "after": 2})
    with pool.connection() as conn:
        conn.execute("update orders set status = 'cancelled' where tenant = 'aurora'")
        conn.execute("insert into worker_status values ('worker', now())")

    answer = press(client)
    assert (answer.status_code, answer.headers["location"]) == (303, "/chat?done=reset")
    assert "as in the client&#39;s data again" in client.get("/chat?done=reset").text
    for table in ("events", "refunds", "handovers", "customers", "audit_log"):
        assert count(pool, table) == 0, table
    for table in ("model_calls", "tool_results", "checkpoints", "checkpoint_writes"):
        assert count(pool, table) == 0, table
    assert (count(pool, "orders"), count(pool, "policies")) == (184, 4)
    assert count(pool, "orders where status = 'cancelled' and tenant = 'aurora'") < 20
    # The login still works, and /health still sees the worker
    assert count(pool, "approvers") == count(pool, "worker_status") == 1
    assert client.get("/health").status_code == 200

    # The numbers go on: a page from before cannot decide about a new refund
    client.post("/webhook", json=sample("e01"))
    with pool.connection() as conn:
        assert conn.execute("select min(id) from refunds").fetchone()[0] > 1
    assert (
        client.post("/refunds/1/approve", data={"seen_messages": 1}).status_code == 404
    )


def test_the_same_refund_after_a_reset_is_paid_once(
    browser: Browser, pool: ConnectionPool, provider: FakeProvider
) -> None:
    """The key is made from the order, and the provider still knows it."""
    client = browser("Rahim", *ALL)
    settings = Settings(TEST_URL, provider.url)
    for _ in range(2):
        client.post("/webhook", json=sample("e01"))
        with pool.connection() as conn:
            [refund] = conn.execute("select id from refunds").fetchone()
        form = {"photo": "true", "seen_messages": 1}
        assert client.post(f"/refunds/{refund}/approve", data=form).status_code == 303
        assert press(client).status_code == 409  # not while it is being paid
        assert count(pool, "refunds") == 1
        assert send_one(pool, PaymentClient(provider.url), settings)
        assert count(pool, "refunds where state = 'paid'") == 1
        assert press(client).status_code == 303
    assert len(provider.refunds) == 1


def test_not_while_a_message_is_being_answered(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Rahim", *ALL)
    client.post("/webhook", json=sample("e01"))
    with pool.connection() as conn:
        conn.execute("update events set state = 'received'")
    answer = press(client)
    assert answer.status_code == 409 and "Nothing was deleted" in answer.text
    assert count(pool, "events") == 1


def test_it_does_not_wait_for_ever(
    browser: Browser, pool: ConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert WAIT_SECONDS == 5
    monkeypatch.setattr("support_agent.staff.demo_reset.WAIT_SECONDS", 0.1)
    browser().post("/webhook", json=sample("e01"))
    with pool.connection() as conn:
        conn.execute("select 1 from customers for update")
        with pytest.raises(Busy):
            reset(TEST_URL)
    assert count(pool, "events") == 1


def test_who_may_do_it(browser: Browser, pool: ConnectionPool) -> None:
    client = browser("Rahim", *ALL)
    client.post("/webhook", json=sample("e01"))
    assert press(browser()).headers["location"] == "/login"
    some = browser("Karim", "aurora", "bytekart")
    assert press(some).status_code == 404
    assert "/demo/reset" not in some.get("/chat").text
    foreign = {"sec-fetch-site": "cross-site"}
    form = {"sure": "true"}
    answer = client.post("/demo/reset", data=form, headers=foreign)
    assert answer.status_code == 403
    without_tick = client.post("/demo/reset")
    assert without_tick.status_code == 400
    assert "/demo/reset" in without_tick.text
    assert count(pool, "events") == 1


def test_it_does_not_exist_without_demo_mode(
    serve: Serve, pool: ConnectionPool
) -> None:
    with serve(FakeModel(), session_secret="s" * 32) as service:
        client = TestClient(service.app, base_url="https://testserver")
        with pool.connection() as conn:
            token = save(conn, "Rahim", ALL)
        client.post("/login", data={"token": token})
        assert press(client).status_code == 404
    assert count(pool, "orders") == 184
