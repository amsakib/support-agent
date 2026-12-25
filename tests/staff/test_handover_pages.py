"""Handovers in the conversation."""

import pytest
from conftest import Browser
from psycopg_pool import ConnectionPool
from rows import sample, without_our_script

from support_agent.messages.handovers import hand_over

PAGE = "/conversations/1"  # the first message in the database


@pytest.fixture
def ticket(browser: Browser) -> int:
    """e11: the customer of e01 asks for a person."""
    client = browser()
    for event_id in ("e01", "e02", "e11"):
        assert client.post("/webhook", json=sample(event_id)).status_code == 200
    return 1


def test_what_the_person_sees(
    browser: Browser, pool: ConnectionPool, ticket: int
) -> None:
    page = browser("Rahim", "aurora").get(PAGE).text
    with pool.connection() as conn:
        [(reason,)] = conn.execute("select reason from handovers")
    for fact in (
        *("Aurora customer 01711-000001", reason, "Waiting for a person"),
        *(sample(one)["text"] for one in ("e01", "e02", "e11")),
        "Refund ORD-2001: needs approval",
    ):
        assert fact in page, fact


def test_the_order_is_shown_with_its_holds(
    browser: Browser, pool: ConnectionPool, ticket: int
) -> None:
    with pool.connection() as conn:
        conn.execute("update handovers set order_id = 'ORD-2001'")
        conn.execute(
            "update orders set holds = '{possible_double_order}'"
            " where tenant = 'aurora' and order_id = 'ORD-2001'"
        )
    page = browser("Rahim", "aurora").get(PAGE).text
    assert "Order ORD-2001" in page and "Jamdani saree" in page
    assert "ordered this twice" in page
    assert "27-inch monitor" not in page  # ByteKart's ORD-2001


def test_closing(browser: Browser, ticket: int) -> None:
    url = f"/handovers/{ticket}/close"
    rahim, karim = browser("Rahim", "aurora"), browser("Karim", "aurora")
    stranger = browser("Nadia", "bytekart")

    assert sample("e11")["text"] not in stranger.get(PAGE).text
    assert stranger.post(url, data={"note": "x"}).status_code == 404
    assert rahim.post(url).status_code == 400
    assert "Waiting for a person" in rahim.get(PAGE).text

    assert rahim.post(url, data={"note": "called back"}).status_code == 303
    second = karim.post(url, data={"note": "x"})
    assert second.status_code == 409
    assert "Already closed by Rahim at" in second.text
    assert "called back" in second.text
    assert "called back" not in stranger.get(PAGE).text


def test_text_from_outside_is_shown_as_text(
    browser: Browser, pool: ConnectionPool
) -> None:
    """The model writes the reason, and a customer can influence what it writes."""
    client = browser()
    evil = "<script>alert(1)</script>"
    client.post("/webhook", json=sample("e06") | {"text": f"ORD-2001 status? {evil}"})
    with pool.connection() as conn:
        conn.execute("delete from handovers")
        hand_over(conn, tenant="bytekart", event=1, reason=evil)
    page = browser("Rahim", "bytekart").get(PAGE).text
    assert page.count("&lt;script&gt;alert(1)") == 2
    assert "<script" not in without_our_script(page)
