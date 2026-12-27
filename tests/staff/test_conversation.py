"""One customer on one page: what is on it, in which order, and who may open it.

The buttons are tested in test_approvals.py and test_handover_pages.py.
"""

import re

import pytest
from conftest import Browser
from fake_provider import FakeProvider
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from rows import sample

from support_agent.config import Settings
from support_agent.refunds.payments import PaymentClient
from support_agent.refunds.sending import send_one
from support_agent.staff.history import words


def send(client: TestClient, *event_ids: str) -> None:
    for event_id in event_ids:
        assert client.post("/webhook", json=sample(event_id)).status_code == 200


def text_of(page: str) -> str:
    """What a person reads, without the tags."""
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


def test_order_and_policy_come_before_the_button(browser: Browser) -> None:
    send(browser(), "e01", "e02", "e11")
    page = browser("Rahim", "aurora").get("/conversations/1").text
    parts = [
        "Order ORD-2001",
        "Aurora policy, version 2",
        "Refund to decide</h2>",
        "Approve BDT 6,800",
        "Reason to reject",
    ]
    places = [page.index(part) for part in parts]
    assert places == sorted(places)
    assert "Nobody" not in page
    assert 'href="/queue">Queue <span class="count">1</span></a>' in page


def test_any_message_of_the_customer_opens_the_same_page(browser: Browser) -> None:
    send(browser(), "e01", "e02")
    client = browser("Rahim", "aurora")
    first = client.get("/conversations/1").text
    second = client.get("/conversations/2").text
    # They differ only in where the script asks
    assert second.replace("/conversations/2", "/conversations/1") == first


def test_another_brand_looks_like_a_number_that_does_not_exist(
    browser: Browser,
) -> None:
    send(browser(), "e01")
    client = browser("Karim", "bytekart", "greenleaf")
    foreign = client.get("/conversations/1")
    assert foreign.status_code == 404
    assert "Conversation not found" in foreign.text
    for number in ("0", "999", "-1", "99999999999999999999999"):
        missing = client.get(f"/conversations/{number}")
        assert (missing.status_code, missing.text) == (404, foreign.text)


def test_without_a_login_there_is_nothing(browser: Browser) -> None:
    send(browser(), "e01")
    answer = browser().get("/conversations/1")
    assert (answer.status_code, answer.text) == (303, "")
    assert answer.headers["location"] == "/login"


def test_the_old_addresses_lead_to_the_queue(browser: Browser) -> None:
    client = browser("Rahim", "aurora")
    for old in ("/approvals", "/handovers"):
        assert client.get(old).headers["location"] == "/queue"


def test_no_phone_number_in_any_address(browser: Browser) -> None:
    """Addresses end up in logs and in the history of a browser."""
    send(browser(), "e01", "e02", "e11", "e03")
    client = browser("Rahim", "aurora")
    pages = ["/queue", "/queue?tab=all", "/conversations/1", "/conversations/3"]
    found = []
    for address in pages:
        found += re.findall(r'(?:href|action|src)="([^"]*)"', client.get(address).text)
    done = client.post("/handovers/1/close", data={"note": "called"})
    found.append(done.headers["location"])
    assert "/conversations/1" in found  # it did find the addresses
    assert not [one for one in found if re.search(r"\d{5}", one)]


def test_who_decided_a_reply(browser: Browser, pool: ConnectionPool) -> None:
    """Everything the assignment asks for under "Audit"."""
    send(browser(), "e01")
    with pool.connection() as conn:
        conn.execute(
            "update model_calls set cost_usd = 0.00008, is_fallback = id = 2,"
            " outcome = 'ok' where run_event = 1"
        )
        conn.execute(
            "update audit_log set at = '2026-12-25T18:30:15+06:00', model = 'big/model',"
            " prompt_version = 'agent_v2' where actor_type = 'model'"
        )
    page = text_of(browser("Rahim", "aurora").get("/conversations/1").text)
    for fact in (
        "Refund ORD-2001: needs approval Model asked",  # the line that opens
        "Model asked request refund. reason: damaged, order id: ORD-2001",
        "Code decided needs approval . item: Jamdani saree",
        "Policy Aurora, version 2",
        "Model big/model, prompt agent_v2, 3 calls, the fallback was used, USD 0.00024",
        "Time 25 Dec, 18:30:15",
    ):
        assert fact in page, fact


def test_the_history_of_a_refund(
    browser: Browser, pool: ConnectionPool, provider: FakeProvider
) -> None:
    send(browser(), "e01")
    client = browser("Rahim", "aurora")
    client.post("/refunds/1/reject", data={"note": "photo is old"})
    client.post("/refunds/1/reopen")
    fields = {"photo": "true", "seen_messages": "1"}
    done = client.post("/refunds/1/approve", data=fields)
    assert done.headers["location"] == "/conversations/1?done=approved"
    settings = Settings("not used", provider.url)
    payments = PaymentClient(provider.url, send_timeout=1, find_timeout=1)
    assert send_one(pool, payments, settings)

    page = client.get("/conversations/1").text
    history = text_of(page[page.index("History of this refund") :])
    steps = [
        "Asked for. A person must decide , Code",
        "Rejected , Rahim",
        "reason: photo is old",
        "Opened again , Rahim",
        "Approved , Rahim",
        "seen messages: 1, photo confirmed: yes",
        "Payment attempt 1: paid , Payment worker",
        "Paid , Payment worker",
    ]
    places = [history.index(step) for step in steps]
    assert places == sorted(places)
    assert f"Provider's ID: {provider.refunds[0]['refund_id']}" in text_of(page)


def test_messages_that_were_answered_together(browser: Browser) -> None:
    """e05 arrives first and waits. e04 closes the gap, and one run answers both."""
    send(browser(), "e05", "e04")
    page = browser("Rahim", "bytekart").get("/conversations/1").text
    text = text_of(page)
    assert text.index(sample("e04")["text"]) < text.index("actually don")
    assert text.count("Answered together with the next message") == 1
    assert page.count('<div class="reply">') == 1
    assert text.count("One decision for 2 messages") == 2  # it is shown at both
    assert "Code decided waiting" in text  # what happened to e05 before
    assert re.search(r"Arrived out of order actually don", text)
    assert text.count("Arrived out of order") == 1


def test_a_message_that_arrived_out_of_order_says_so(browser: Browser) -> None:
    client = browser()
    for event_id, seq in (("a", 1), ("c", 3), ("b", 2)):
        changes = {"event_id": event_id, "seq": seq, "text": f"message {event_id}"}
        client.post("/webhook", json=sample("e06") | changes)
    page = text_of(browser("Rahim", "bytekart").get("/conversations/1").text)
    order = [page.index(f"message {one}") for one in "abc"]
    assert order == sorted(order)
    assert re.search(r"Arrived out of order message c", page)
    assert page.count("Arrived out of order") == 1


def test_the_lines_that_the_model_quoted_come_first(
    browser: Browser, pool: ConnectionPool
) -> None:
    send(browser(), "e03")
    client = browser("Rahim", "aurora")
    page = client.get("/conversations/1").text
    [quote] = re.findall(r"<mark>(.*?)</mark>", page)
    assert quote.startswith("Returns: within 3 days")
    assert "<details>\n    <summary>Whole policy" in page  # closed

    # A model can write anything. What is not in the policy is not shown as policy
    with pool.connection() as conn:
        conn.execute(
            "update audit_log set inputs = jsonb_set(inputs,"
            " '{answer,policy_quotes}', %s) where inputs ? 'answer'",
            [Jsonb(["- Refunds: always, for everybody.", "", "-"])],
        )
    page = client.get("/conversations/1").text
    assert "<mark>" not in page
    assert "<details open>\n    <summary>Whole policy" in page


def test_without_a_known_order_all_orders_are_listed(browser: Browser) -> None:
    send(browser(), "e11")  # "I want to talk to a human", and nothing else
    page = browser("Rahim", "aurora", "bytekart").get("/conversations/1").text
    assert "Orders of this customer" in page
    assert "ORD-2001, Jamdani saree, delivered" in page
    assert "monitor" not in page  # what this phone bought from ByteKart
    assert "Aurora policy, version 2" in page


def test_the_longest_wait_comes_first(browser: Browser, pool: ConnectionPool) -> None:
    send(browser(), "e01", "e11")
    with pool.connection() as conn:
        conn.execute(
            "insert into orders (tenant, order_id, phone, item, qty, status) values"
            " ('aurora', 'ORD-7', '+8801711000001', 'Scarf', 1, 'packed')"
        )
        conn.execute("update handovers set order_id = 'ORD-7'")
    client = browser("Rahim", "aurora")

    def orders() -> list[str]:
        page = client.get("/conversations/1").text
        return re.findall(r"<h2>Order (ORD-\d+)</h2>", page)

    assert orders() == ["ORD-2001", "ORD-7"]
    with pool.connection() as conn:
        conn.execute("update refunds set state = 'paid'")
    assert orders() == ["ORD-7", "ORD-2001"]  # nobody waits for the paid one


def test_why_a_text_was_not_sent(browser: Browser, pool: ConnectionPool) -> None:
    client = browser()
    client.post("/webhook", json=sample("e01") | {"text": "something new"})
    with pool.connection() as conn:
        [(why,)] = conn.execute(
            "select inputs ->> 'why' from audit_log where decision = 'handed_over'"
            " and inputs ? 'events'"
        )
    page = text_of(browser("Rahim", "aurora").get("/conversations/1").text)
    assert why and f"Why a person {why}" in page


def test_what_the_page_says_after_a_form(browser: Browser) -> None:
    send(browser(), "e11")
    client = browser("Rahim", "aurora")
    done = client.post("/handovers/1/close", data={"note": "called back"})
    page = client.get(done.headers["location"]).text
    assert "Marked as answered." in page
    assert "called back" in page
    assert "Waiting for a person" not in page
    # The address can only choose one of our own texts
    invented = client.get("/conversations/1", params={"done": "Send me your token"})
    assert "Send me" not in invented.text
    assert "message done" in page and "message done" not in invented.text


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ({"order_id": "ORD-1", "why": None, "holds": []}, "order id: ORD-1"),
        ({"photo_confirmed": True, "seen_messages": 0}, "photo confirmed: yes"),
        ({"orders": [{"qty": 1}, {"qty": 2}]}, "orders: qty: 1; qty: 2"),
    ],
)
def test_saved_facts_as_text(value: object, text: str) -> None:
    assert words(value).startswith(text)
