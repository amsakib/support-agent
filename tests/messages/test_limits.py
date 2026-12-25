"""How many new messages the webhook takes in one minute."""

from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import Browser, Serve
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from support_agent.agent.fake_model import FakeModel
from support_agent.config import load_settings


def send(
    client: TestClient, number: int, phone: str = "01711000001", **more: Any
) -> Any:
    event = {
        "event_id": f"m{phone}-{number}",
        "tenant": "aurora",
        "from": phone,
        "seq": number,
        "sent_at": datetime.now(UTC).isoformat(),
        "text": f"hello {number}",
    }
    return client.post("/webhook", json=event | more)


def saved(pool: ConnectionPool) -> int:
    with pool.connection() as conn:
        return conn.execute("select count(*) from events").fetchone()[0]


def a_minute_later(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        conn.execute(
            "update events set received_at = received_at - interval '61 seconds'"
        )


def test_one_sender(serve: Serve, pool: ConnectionPool) -> None:
    with serve(FakeModel(), sender_limit_per_minute=2) as client:
        assert [send(client, one).status_code for one in (1, 2)] == [200, 200]
        refused = send(client, 3)
        assert (refused.status_code, refused.headers["retry-after"]) == (429, "60")
        assert saved(pool) == 2
        # A known message is answered as always: a channel may repeat it at any time
        assert send(client, 2).json()["status"] == "done"
        # Others are not affected, also with the same number at another brand
        assert send(client, 1, "01711000002").status_code == 200
        assert send(client, 9, tenant="bytekart").status_code == 200
        a_minute_later(pool)
        # The refused message comes again with the same ID, and nothing is missing
        assert send(client, 3).json()["status"] == "done"


def test_everybody_together(serve: Serve, pool: ConnectionPool) -> None:
    with serve(FakeModel(), total_limit_per_minute=2) as client:
        phones = ["01711000001", "01711000002", "01711000003"]
        codes = [send(client, 1, phone).status_code for phone in phones]
        assert codes == [200, 200, 429]
        a_minute_later(pool)
        assert send(client, 1, phones[2]).status_code == 200


def test_the_test_chat_says_it(browser: Browser, pool: ConnectionPool) -> None:
    client = browser("Rahim", "aurora")
    form = {"customer": 1, "text": "hello"}
    codes = [client.post("/chat/send", data=form).status_code for _ in range(11)]
    assert codes == [303] * 10 + [429]
    page = client.post("/chat/send", data=form).text
    assert "Too many messages in the last minute" in page
    assert saved(pool) == 10


def test_the_settings() -> None:
    needed = {"DATABASE_URL": "x", "PAYMENT_URL": "x"}
    settings = load_settings(needed)
    limits = (settings.sender_limit_per_minute, settings.total_limit_per_minute)
    assert limits == (10, 100)
    changed = load_settings(needed | {"SENDER_LIMIT_PER_MINUTE": "3"})
    assert changed.sender_limit_per_minute == 3
    with pytest.raises(ValueError, match="many"):
        load_settings(needed | {"TOTAL_LIMIT_PER_MINUTE": "many"})
