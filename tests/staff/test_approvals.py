"""Refunds in the conversation: who sees what, and what the buttons do."""

import re
from typing import Any

import pytest
from conftest import Browser
from fake_provider import FakeProvider
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool
from rows import sample, without_our_script

from support_agent.config import Settings
from support_agent.orders.cleaning import Hold, Order
from support_agent.refunds.payments import PaymentClient
from support_agent.refunds.sending import send_one
from support_agent.refunds.states import Refund
from support_agent.staff.conversation import why_a_person

PAGE = "/conversations/1"  # the first message in the database
BUTTONS = ["approve", "reject", "reopen", "recheck", "settle"]


def send(client: TestClient, event_id: str, **changes: Any) -> dict[str, Any]:
    answer = client.post("/webhook", json=sample(event_id) | changes)
    assert answer.status_code == 200
    return answer.json()


@pytest.fixture
def saree(browser: Browser) -> int:
    """e01: a damaged saree of 6,800. Its refund waits, and it needs a photo."""
    [action] = send(browser(), "e01")["actions"]
    assert action["result"] == "needs_approval"
    return 1


def press(client: TestClient, refund: int, button: str, **fields: str) -> Any:
    """Like a person who has just loaded the page. `seen_messages` says otherwise."""
    if button == "approve" and "seen_messages" not in fields:
        shown = re.search(
            rf'/refunds/{refund}/approve">\s*<input type="hidden"'
            r' name="seen_messages" value="(\d+)"',
            client.get(PAGE).text,
        )
        fields["seen_messages"] = shown[1] if shown else "1"
    return client.post(f"/refunds/{refund}/{button}", data=fields)


def state(pool: ConnectionPool) -> str:
    with pool.connection() as conn:
        [(state,)] = conn.execute("select state from refunds")
    return state


def set_state(pool: ConnectionPool, state: str) -> None:
    with pool.connection() as conn:
        conn.execute("update refunds set state = %s", [state])


def test_everything_needed_for_a_decision_is_there(
    browser: Browser, saree: int
) -> None:
    send(browser(), "e02")  # the same refund once more
    page = browser("Rahim", "aurora").get(PAGE).text
    assert "wrong order" not in page
    assert page.count("Approve BDT 6,800") == 1  # two messages, one refund
    for fact in (
        *("Order ORD-2001", "Jamdani saree", "bKash", "delivered"),
        *("Aurora customer 01711-000001", "not verified"),
        *(sample("e01")["text"], sample("e02")["text"]),
        *("Above BDT 2,000", "reports damage", "Photo required", "policy, version 2"),
        "I have seen the photo",
    ):
        assert fact in page, fact


def test_without_a_login_there_is_nothing(
    browser: Browser, pool: ConnectionPool, saree: int
) -> None:
    client = browser()
    answers = [client.get(one) for one in (PAGE, "/approvals", "/handovers")]
    answers += [press(client, saree, one, photo="true", note="x") for one in BUTTONS]
    answers.append(client.post("/handovers/1/close", data={"note": "x"}))
    for answer in answers:
        assert (answer.status_code, answer.text) == (303, "")
        assert answer.headers["location"] == "/login"
    assert state(pool) == "needs_approval"


@pytest.mark.parametrize("start", ["needs_approval", "unresolved", "rejected"])
def test_another_brand_is_not_found(
    browser: Browser, pool: ConnectionPool, saree: int, start: str
) -> None:
    set_state(pool, start)
    client = browser("Karim", "bytekart", "greenleaf")
    assert "ORD-2001" not in client.get(PAGE).text
    for button in BUTTONS:
        answer = press(client, saree, button, photo="true", note="x")
        assert answer.status_code == 404
        assert "Refund not found" in answer.text
        assert "ORD-2001" not in answer.text
        missing = press(client, 999, button, photo="true", note="x")
        assert missing.text == answer.text  # no hint that it exists
    assert state(pool) == start


def test_a_damaged_item_needs_the_photo(
    browser: Browser, pool: ConnectionPool, saree: int
) -> None:
    client = browser("Rahim", "aurora")
    answer = press(client, saree, "approve")
    assert answer.status_code == 400
    assert "seen the photo" in answer.text
    assert state(pool) == "needs_approval"

    assert press(client, saree, "approve", photo="true").status_code == 303
    assert state(pool) == "approved"
    with pool.connection() as conn:
        row = conn.execute("select decided_by, photo_confirmed_by from refunds")
        assert row.fetchone() == ("Rahim", "Rahim")


def test_a_new_message_stops_the_approval_until_it_was_shown(
    browser: Browser, pool: ConnectionPool, saree: int
) -> None:
    client = browser("Rahim", "aurora")
    send(browser(), "e06")  # the same phone writes to ByteKart, which changes nothing
    page = client.get(PAGE).text
    assert 'name="seen_messages" value="1"' in page

    taken_back = "never mind, I will keep it"
    send(browser(), "e02", text=taken_back)
    answer = press(client, saree, "approve", photo="true", seen_messages="1")
    assert answer.status_code == 409
    assert "Nothing was approved. The customer wrote again" in answer.text
    assert taken_back in answer.text  # nobody has to look for it
    assert state(pool) == "needs_approval"

    assert press(client, saree, "approve", photo="true").status_code == 303
    assert state(pool) == "approved"


@pytest.mark.parametrize("seen", [None, "", "0", "2", "99999999999999999999", "x"])
def test_a_missing_or_invented_number_approves_nothing(
    browser: Browser, pool: ConnectionPool, saree: int, seen: str | None
) -> None:
    fields = {"photo": "true"} | ({} if seen is None else {"seen_messages": seen})
    answer = browser("Rahim", "aurora").post(f"/refunds/{saree}/approve", data=fields)
    assert answer.status_code in (409, 422)
    assert state(pool) == "needs_approval"


def test_the_second_person_sees_who_was_first(
    browser: Browser, pool: ConnectionPool, saree: int
) -> None:
    rahim, karim = browser("Rahim", "aurora"), browser("Karim", "aurora")
    assert press(rahim, saree, "approve", photo="true").status_code == 303
    for button in ("approve", "reject"):
        answer = press(karim, saree, button, photo="true", note="no")
        assert answer.status_code == 409
        assert re.search(
            r"Already approved by Rahim at \d\d \w+, \d\d:\d\d", answer.text
        )
    assert state(pool) == "approved"


def test_paid_is_shown_only_when_it_is_paid(
    browser: Browser, pool: ConnectionPool, provider: FakeProvider, saree: int
) -> None:
    client = browser("Rahim", "aurora")
    press(client, saree, "approve", photo="true")
    for before in ("approved", "sending"):
        set_state(pool, before)
        page = client.get(PAGE).text
        assert "Approved, sending" in page
        assert "Paid" not in page

    set_state(pool, "approved")
    settings = Settings("not used", provider.url)
    assert send_one(
        pool, PaymentClient(provider.url, send_timeout=1, find_timeout=1), settings
    )
    assert "<strong>Paid.</strong>" in client.get(PAGE).text
    assert len(provider.refunds) == 1


def test_rejecting_and_reopening(
    browser: Browser, pool: ConnectionPool, saree: int
) -> None:
    client = browser("Rahim", "aurora")
    assert press(client, saree, "reject").status_code == 400  # a reason is needed
    assert state(pool) == "needs_approval"
    assert press(client, saree, "reject", note="old photo").status_code == 303
    page = client.get(PAGE).text
    assert "Rejected" in page and "old photo" in page
    assert press(client, saree, "reopen").status_code == 303
    assert "Approve BDT 6,800" in client.get(PAGE).text


@pytest.mark.parametrize("button", ["approve", "reject"])
def test_a_decision_reminds_to_tell_the_customer(
    browser: Browser, saree: int, button: str
) -> None:
    client = browser("Rahim", "aurora")
    answer = press(client, saree, button, photo="true", note="old photo")
    assert answer.status_code == 303
    page = client.get(answer.headers["location"]).text
    assert "The customer has not been told" in page


def test_an_unresolved_refund(
    browser: Browser, pool: ConnectionPool, provider: FakeProvider, saree: int
) -> None:
    """The provider refuses it. A person tries again, then settles it by hand."""
    client = browser("Rahim", "aurora")
    press(client, saree, "approve", photo="true")
    payments = PaymentClient(provider.url, send_timeout=1, find_timeout=1)
    settings = Settings("not used", provider.url, refund_first_wait_seconds=0)

    provider.send_script = [409]
    assert send_one(pool, payments, settings)
    page = client.get(PAGE).text
    assert page.count("Payment not confirmed") == 3  # tag, state and history
    assert "Payment attempt 1: conflict" in page
    with pool.connection() as conn:
        [(why,)] = conn.execute(
            "select inputs ->> 'why' from audit_log order by id desc limit 1"
        )
    assert f"What went wrong: {why}</p>" in page

    assert press(client, saree, "recheck").status_code == 303
    assert state(pool) == "sending"

    set_state(pool, "unresolved")
    assert press(client, saree, "settle").status_code == 400  # a note is needed
    assert state(pool) == "unresolved"
    assert press(client, saree, "settle", note="paid by bank").status_code == 303
    page = client.get(PAGE).text
    assert "Settled by hand" in page and "paid by bank" in page
    assert "Check again" not in page
    assert send_one(pool, payments, settings) is False
    assert provider.refunds == []


def test_customer_text_is_shown_as_text(browser: Browser, saree: int) -> None:
    evil = "<script>alert(1)</script> ORD-2001 <b>approved</b>"
    send(browser(), "e02", text=evil)
    client = browser("Rahim", "aurora")
    page = without_our_script(client.get(PAGE).text)
    assert "&lt;script&gt;alert(1)&lt;/script&gt; ORD-2001 &lt;b&gt;" in page
    assert "<script" not in page and "<b>" not in page
    note = '"><script>alert(2)</script>'
    press(client, saree, "reject", note=note)
    assert "<script" not in without_our_script(client.get(PAGE).text)


def test_only_messages_to_this_brand(
    browser: Browser, pool: ConnectionPool, saree: int
) -> None:
    """Everything the customer wrote to this brand, also about something else. Not what
    the same phone writes to another brand."""
    client = browser()
    with pool.connection() as conn:
        # As if it had come first. The request of e01 has ID 1
        conn.execute("alter table events alter id restart with 1000")
        conn.execute(
            "insert into events (tenant, event_id, phone, seq, sent_at, body, state, id)"
            " overriding system value select tenant, 'old', phone, 1, sent_at,"
            " 'where is ORD-20011?', 'done', 0 from events"
        )
    send(client, "e06")  # the same phone asks ByteKart about its own ORD-2001
    page = browser("Rahim", "aurora", "bytekart").get(PAGE).text
    assert sample("e01")["text"] in page
    assert "where is ORD-20011?" in page
    assert sample("e06")["text"] not in page


def test_a_message_that_overtook_the_request_is_shown(browser: Browser) -> None:
    client = browser()
    rahim = browser("Rahim", "aurora")
    warning = "arrived in the wrong order"
    taken_back = "never mind, I will keep it"
    send(client, "e02", text=taken_back)  # `seq` 2, before e01
    send(client, "e01")
    page = rahim.get(PAGE).text
    assert taken_back in page and warning in page


def test_why_a_person_must_look() -> None:
    def reasons(reason: str, amount: int = 500, **order: Any) -> str:
        facts = {"status": "delivered", "payment": "card", "holds": frozenset()} | order
        refund = Refund(
            *(1, "aurora", "ORD-1", amount, "needs_approval", reason, False, None),
            *(1, 1, None, None, 0, None),
        )
        phone = "+8801711000001"
        return " ".join(
            why_a_person(
                refund,
                Order("aurora", "ORD-1", phone, "x", 1, amount, None, **facts),
            )
        )

    assert "Above" not in reasons("other", 2000)
    assert "Above BDT 2,000" in reasons("other", 2001)
    assert "cash" in reasons("damaged", payment="COD")
    assert "not refunded before" in reasons("other", status="cancelled")
    assert "not refunded before" not in reasons("cancelled", status="cancelled")
    for status in ("placed", "packed", "shipped"):
        assert "The order is not cancelled" in reasons("other", status=status)
    for status in ("delivered", "cancelled", None):
        assert "The order is not cancelled" not in reasons("other", status=status)
    for hold in Hold:
        assert len(reasons("other", holds=frozenset({hold}))) > len(reasons("other"))


def test_the_model_is_never_asked_by_a_page(browser: Browser, saree: int) -> None:
    client = browser("Rahim", "aurora")
    client.app.state.agent = None  # any use of it would fail
    assert client.get(PAGE).status_code == 200
    assert client.get("/queue").status_code == 200
