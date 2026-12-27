"""The queue: who is in it, in which order, and who may see it."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import Browser
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool
from rows import add_event, sample, without_our_script

from support_agent.messages.handovers import hand_over
from support_agent.staff.pages import waited
from support_agent.staff.queue import handover_label

ALL = ("aurora", "bytekart", "greenleaf")


def send(client: TestClient, *event_ids: str) -> None:
    for event_id in event_ids:
        assert client.post("/webhook", json=sample(event_id)).status_code == 200


def rows(client: TestClient, **filters: str) -> list[str]:
    """The text of each row, without the tags."""
    answer = client.get("/queue", params=filters)
    assert answer.status_code == 200
    body = answer.text.partition("<tbody>")[2].partition("</tbody>")[0]
    texts = re.findall(r"<tr>(.*?)</tr>", body, re.DOTALL)
    return [" ".join(re.sub(r"<[^>]+>", " ", text).split()) for text in texts]


def test_only_after_the_login(browser: Browser) -> None:
    assert browser().get("/queue").headers["location"] == "/login"
    assert browser("Rahim", "aurora").get("/queue").status_code == 200


def test_one_customer_is_one_row(browser: Browser) -> None:
    """A refund that waits, and "I want to talk to a human": one person, one problem."""
    send(browser(), "e01", "e02", "e11")
    client = browser("Rahim", "aurora")
    [row] = rows(client)
    for fact in (
        *("Just now", "Aurora", "…0001", "3 messages"),
        *("Approve BDT 6,800", "Needs a person"),
        *("ORD-2001", "Jamdani saree, delivered", sample("e11")["text"]),
    ):
        assert fact in row, fact
    page = client.get("/queue").text
    assert "1 customer needs a person" in page
    assert (
        'href="/queue" aria-current="page">Queue <span class="count">1</span></a>'
        in page
    )
    assert "01711000001" not in page  # only the last four digits


def test_the_same_phone_at_two_brands_is_two_rows(
    browser: Browser, pool: ConnectionPool
) -> None:
    with pool.connection() as conn:
        for tenant in ("aurora", "bytekart"):
            event = add_event(conn, tenant, state="done", body=f"for {tenant}")
            hand_over(conn, tenant=tenant, event=event, reason="asked for a person")
    both = rows(browser("Rahim", *ALL))
    assert len(both) == 2
    assert "for bytekart" not in both[0] and "for aurora" not in both[1]


def test_nobody_sees_another_brand(browser: Browser, pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        for tenant in ALL:
            event = add_event(conn, tenant, state="done", body=f"for {tenant}")
            hand_over(conn, tenant=tenant, event=event, reason="x")
            add_event(conn, tenant, "e02", phone="+8801711000002", state="waiting")
    everybody, rahim = browser("Nadia", *ALL), browser("Rahim", "aurora")
    for tab in ("needs", "progress", "all"):
        count = 2 if tab == "all" else 1
        assert len(rows(everybody, tab=tab)) == 3 * count
        assert len(rows(everybody, tab=tab, brand="bytekart")) == count
        own = rows(rahim, tab=tab)
        assert len(own) == count
        assert all("Aurora" in row for row in own)
        # The menu counts everything that is the person's own, whatever the filter
        page = everybody.get("/queue", params={"tab": tab, "brand": "aurora"}).text
        assert 'Queue <span class="count">3</span></a>' in page

    foreign = rahim.get("/queue", params={"brand": "bytekart"})
    invented = rahim.get("/queue", params={"brand": "nobody"})
    assert foreign.status_code == invented.status_code == 404
    assert foreign.text == invented.text
    page = rahim.get("/queue").text
    assert "ByteKart" not in page
    # Not even how many wait at the other brands
    for name in ("Queue", "Needs you", "In progress"):
        assert f'{name} <span class="count">1</span></a>' in page
    assert page.count('class="count"') == 3


def test_the_longest_wait_comes_first(browser: Browser, pool: ConnectionPool) -> None:
    waits = {"+8801711000001": 5, "+8801711000002": 130, "+8801711000003": 40}
    with pool.connection() as conn:
        for number, (phone, minutes) in enumerate(waits.items()):
            event = add_event(conn, event_id=f"e{number}", phone=phone, state="done")
            hand_over(conn, tenant="aurora", event=event, reason="x")
            conn.execute(
                "update events set received_at = now() - make_interval(mins => %s)"
                " where id = %s",
                [minutes, event],
            )
        # A new message does not send the customer back to the end
        add_event(conn, event_id="new", phone="+8801711000002", seq=2, state="done")

    def order(tab: str) -> list[tuple[str, str]]:
        found = rows(client, tab=tab)
        return [re.match(r"(.*) Aurora …(\d+)", row).groups() for row in found]

    client = browser("Rahim", "aurora")
    assert order("needs") == [
        ("2 h 10 min", "0002"),
        ("40 min", "0003"),
        ("5 min", "0001"),
    ]
    # There the last message counts, and not the oldest open need
    assert order("all") == [("Just now", "0002"), ("40 min", "0003"), ("5 min", "0001")]


@pytest.mark.parametrize(
    ("state", "tab", "label"),
    [
        ("needs_approval", "needs", "Approve BDT 6,800"),
        ("unresolved", "needs", "Payment not confirmed BDT 6,800, 8 attempts"),
        ("approved", "progress", "Sending BDT 6,800"),
        ("sending", "progress", "Sending BDT 6,800"),
        ("paid", "all", "Nothing open"),
        ("rejected", "all", "Nothing open"),
        ("settled", "all", "Nothing open"),
    ],
)
def test_where_a_refund_is_shown(
    browser: Browser, pool: ConnectionPool, state: str, tab: str, label: str
) -> None:
    send(browser(), "e01")
    with pool.connection() as conn:
        conn.execute("update refunds set state = %s, attempts = 8", [state])
    client = browser("Rahim", "aurora")
    for one in ("needs", "progress", "all"):
        found = rows(client, tab=one)
        assert len(found) == (one in (tab, "all")), one
        assert all(label in row for row in found)


def test_what_goes_on_by_itself(browser: Browser, pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        add_event(conn)
        add_event(conn, event_id="e02", phone="+8801711000002", state="waiting")
    client = browser("Rahim", "aurora")
    first, second = rows(client, tab="progress")
    assert "Being answered" in first
    assert "Waits for a message An earlier message is missing" in second
    assert rows(client) == []
    assert "Nobody is waiting" in client.get("/queue").text


@pytest.mark.parametrize("address", ["/queue", "/dashboard"])
def test_no_count_when_nobody_waits(browser: Browser, address: str) -> None:
    page = browser("Rahim", "aurora").get(address).text
    assert "Queue</a>" in page
    assert 'class="count"' not in page


def test_the_label_of_a_handover() -> None:
    def action(kind: str, result: str) -> dict[str, str]:
        return {"type": kind, "result": result}

    assert handover_label(None) == "Needs a person"
    assert handover_label([action("handover_to_human", "handed_over")]) == (
        "Needs a person"
    )
    assert handover_label([action("cancel_order", "refused")]) == "Needs a person"
    for kind, label in (
        ("cancel_order", "Cancellation to check"),
        ("change_address", "Address change to check"),
        ("request_refund", "Refund to check"),
    ):
        both = [action("cancel_order", "refused"), action(kind, "needs_human")]
        assert handover_label(both) == label


def test_text_from_outside_is_shown_as_text(
    browser: Browser, pool: ConnectionPool
) -> None:
    evil = "<script>alert(1)</script>"
    with pool.connection() as conn:
        event = add_event(conn, state="done", body=evil)
        hand_over(conn, tenant="aurora", event=event, reason=evil)
    page = browser("Rahim", "aurora").get("/queue").text
    assert page.count("&lt;script&gt;alert(1)") == 2
    assert "<script" not in without_our_script(page)


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        *[(0, "Just now"), (1, "1 min"), (59, "59 min"), (60, "1 h 0 min")],
        *[(130, "2 h 10 min"), (1500, "1 d 1 h"), (-5, "Just now")],
    ],
)
def test_how_long(minutes: int, text: str) -> None:
    assert waited(datetime.now(UTC) - timedelta(minutes=minutes, seconds=5)) == text
