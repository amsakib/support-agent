"""The dashboard: who may see which numbers, and what it says."""

import re

import psycopg
import pytest
from conftest import Browser
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool
from rows import add_event, add_model_call, age, sample, without_our_script

from support_agent.config import Settings
from support_agent.monitoring.alerts import check

ALL = ("aurora", "bytekart", "greenleaf")
SETTINGS = Settings("unused", "unused")


def text(client: TestClient, address: str = "/dashboard") -> str:
    """What a person reads, without the tags."""
    answer = client.get(address)
    assert answer.status_code == 200
    return " ".join(re.sub(r"<[^>]+>", " ", answer.text).split())


def alive(conn: psycopg.Connection) -> None:
    conn.execute("insert into worker_status values ('worker', now())")


def test_the_first_page(browser: Browser) -> None:
    stranger = browser()
    assert stranger.get("/").headers["location"] == "/dashboard"
    assert stranger.get("/dashboard").headers["location"] == "/login"
    page = browser("Rahim", "aurora").get("/dashboard").text
    places = [page.index(f'id="menu-{one}"') for one in ("dashboard", "queue")]
    assert places == sorted(places)


def test_a_quiet_day(browser: Browser, pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        alive(conn)
    page = text(browser("Rahim", *ALL))
    assert "No alerts" in page and "has stopped" not in page
    for brand in ("Aurora", "ByteKart", "GreenLeaf"):
        assert f"{brand} 0 – – 0 needed the fallback model" in page


def test_the_numbers(browser: Browser, pool: ConnectionPool) -> None:
    """Through the webhook: a refund that waits, and a question."""
    for event_id in ("e01", "e03"):
        assert browser().post("/webhook", json=sample(event_id)).status_code == 200
    with pool.connection() as conn:
        conn.execute("delete from model_calls")
        conn.execute("update events set latency_ms = 1200")
        [event] = conn.execute(
            "select id from events where event_id = 'e01'"
        ).fetchone()
        add_model_call(conn, event, cost_usd=0.0021)
        add_model_call(conn, event, cost_usd=None, outcome="timeout")
        age(conn, event, 3)
    client = browser("Rahim", "aurora")
    page = text(client)
    for fact in (
        "Aurora 2 USD 0.00105 USD 0.0021 together. 1 without an answer in time",
        "1.2 s or less for half of them. 95% within 1.2 s",
        "1 The oldest: 3 h 0 min 0",
    ):
        assert fact in page, fact
    # Where somebody can act
    assert '<a href="/queue?tab=needs&amp;brand=aurora">1</a>' in (
        client.get("/dashboard").text
    )


def test_an_alert_begins_and_ends(browser: Browser, pool: ConnectionPool) -> None:
    client = browser("Rahim", "aurora")
    with pool.connection() as conn:
        alive(conn)
        event = add_event(conn, state="done")
        add_model_call(conn, event, cost_usd=0.02)
        check(conn, SETTINGS)
    page = text(client)
    assert "1 alert" in page and "No alerts" not in page
    assert "Too expensive Aurora USD 0.0200 for each message" in page
    assert "Ended in" not in page

    with pool.connection() as conn:
        conn.execute("update model_calls set cost_usd = 0.001")
        check(conn, SETTINGS)
    page = text(client)
    assert "No alerts" in page
    assert "Too expensive" in page.partition("Ended in the last 24 hours")[2]


@pytest.mark.parametrize("address", ["/dashboard", "/dashboard?live=1"])
def test_nobody_sees_another_brand(
    browser: Browser, pool: ConnectionPool, address: str
) -> None:
    with pool.connection() as conn:
        event = add_event(conn, "bytekart", state="done")
        add_model_call(conn, event, cost_usd=0.0777)
        check(conn, SETTINGS)
    assert "0.0777" in text(browser("Nadia", *ALL), address)
    rahim = text(browser("Rahim", "aurora"), address)
    for foreign in ("ByteKart", "GreenLeaf", "0.0777", "Too expensive"):
        assert foreign not in rahim


def test_a_silent_worker(browser: Browser, pool: ConnectionPool) -> None:
    """It cannot raise an alert about itself."""
    client = browser("Rahim", "aurora")
    page = text(client)
    assert "The worker has stopped" in page
    assert "No alerts" not in page  # that would sound as if all were well
    with pool.connection() as conn:
        alive(conn)
    assert "The worker has stopped" not in text(client)


def test_every_alert_has_a_title(browser: Browser, pool: ConnectionPool) -> None:
    client = browser("Rahim", "aurora")
    kinds = ("cost", "slow", "fallback", "approval", "unresolved")
    with pool.connection() as conn:
        for kind in kinds:
            conn.execute(
                "insert into alerts (tenant, kind, detail) values ('aurora', %s, %s)",
                [kind, "<script>alert(1)</script>"],
            )
    html = client.get("/dashboard").text
    assert "5 alerts" in html
    assert html.count('class="tag alarm"></span>') == 0
    assert "<script" not in without_our_script(html)
