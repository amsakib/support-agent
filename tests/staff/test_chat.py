"""The test chat: it exists only for a demo, and it has no way around the webhook."""

import re

import pytest
from conftest import Browser, Serve
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool
from rows import sample, without_our_script

from support_agent.agent.fake_model import FakeModel
from support_agent.staff.add_approver import save
from support_agent.staff.chat import INVENTED

SAREE, MONITOR, HONEY = 1, 4, 6  # places in the list


def count(pool: ConnectionPool, table: str) -> int:
    with pool.connection() as conn:
        [(number,)] = conn.execute(f"select count(*) from {table}")
    return number


def write(client: TestClient, customer: int, text: str) -> str:
    answer = client.post("/chat/send", data={"customer": customer, "text": text})
    assert answer.status_code == 303, answer.text
    return client.get(answer.headers["location"]).text


@pytest.mark.parametrize("demo", [False, True])
def test_it_exists_only_in_demo_mode(
    serve: Serve, pool: ConnectionPool, demo: bool
) -> None:
    with serve(FakeModel(), session_secret="s" * 32, demo_mode=demo) as service:
        client = TestClient(service.app, base_url="https://testserver")
        with pool.connection() as conn:
            token = save(conn, "Rahim", ["aurora"])
        page = client.post("/login", data={"token": token}).text
        assert ("Test chat" in page) == demo
        assert client.get("/chat").status_code == (200 if demo else 404)
        fields = {"customer": SAREE, "text": "hello"}
        sent = client.post("/chat/send", data=fields)
        assert sent.status_code == (200 if demo else 404)
    assert count(pool, "events") == demo


def test_it_needs_a_login(browser: Browser, pool: ConnectionPool) -> None:
    client = browser()
    answers = [client.get("/chat")]
    for button in ("send", "again", "wrong-order"):
        fields = {"customer": 1, "text": "x", "earlier": "x", "later": "x"}
        answers.append(client.post(f"/chat/{button}", data=fields))
        # Not from another page either, although the cookie would come along
        rahim = browser("Rahim", "aurora")
        foreign = {"sec-fetch-site": "same-site"}
        sent = rahim.post(f"/chat/{button}", data=fields, headers=foreign)
        assert sent.status_code == 403
    for answer in answers:
        assert (answer.status_code, answer.headers["location"]) == (303, "/login")
    assert count(pool, "events") == 0


def test_only_customers_of_the_persons_own_brands(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Karim", "bytekart")
    page = client.get("/chat").text
    assert "ByteKart, 01711-000003" in page
    assert "Aurora" not in page and "GreenLeaf" not in page
    for place in (SAREE, HONEY, 0, -1, 99):
        assert client.get(f"/chat?customer={place}").status_code == 404
        fields = {"customer": place, "text": "x", "earlier": "x", "later": "x"}
        for button in ("send", "again", "wrong-order"):
            assert client.post(f"/chat/{button}", data=fields).status_code == 404
    assert count(pool, "events") == 0


def test_a_phone_number_or_brand_in_the_form_changes_nothing(
    browser: Browser, pool: ConnectionPool
) -> None:
    fields = {"customer": SAREE, "text": "hi", "tenant": "greenleaf", "from": "+880"}
    browser("Rahim", "aurora").post("/chat/send", data=fields | {"phone": "x"})
    with pool.connection() as conn:
        rows = conn.execute("select tenant, phone, event_id from events").fetchall()
    [(tenant, phone, event_id)] = rows
    assert (tenant, phone) == ("aurora", "+8801711000001")
    assert event_id.startswith("chat-")


def test_a_message_goes_the_same_way_as_through_the_webhook(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Rahim", "aurora")
    page = write(client, SAREE, sample("e01")["text"])
    assert "Message 1: Refund ORD-2001: needs approval" in page
    assert "reason: damaged" in page
    assert "Open this conversation as staff" in page
    # It waits for a decision, like every other one
    assert "Approve BDT 6,800" in client.get("/queue").text
    # A message from the channel in between: the next number still follows
    client.post("/webhook", json=sample("e02") | {"seq": 7})
    write(client, SAREE, sample("e11")["text"])
    with pool.connection() as conn:
        rows = conn.execute("select seq from events order by id").fetchall()
    assert [seq for (seq,) in rows] == [1, 7, 8]


def test_the_same_message_twice_acts_once(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Rahim", "aurora")
    nothing = client.post("/chat/again", data={"customer": SAREE})
    assert nothing.status_code == 400
    assert "has not written yet" in nothing.text

    write(client, SAREE, sample("e01")["text"])
    before = [count(pool, one) for one in ("events", "audit_log", "model_calls")]
    again = client.post("/chat/again", data={"customer": SAREE})
    assert again.status_code == 303
    assert "nothing ran" in client.get(again.headers["location"]).text
    after = [count(pool, one) for one in ("events", "audit_log", "model_calls")]
    assert before == after
    assert count(pool, "refunds") == 1


def test_two_in_the_wrong_order_get_one_answer(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Karim", "bytekart")
    form = client.get(f"/chat?customer={MONITOR}").text
    texts = {
        name: re.search(rf'name="{name}" value="([^"]*)"', form)[1].replace(
            "&#39;", "'"
        )
        for name in ("earlier", "later")
    }
    assert texts == {"earlier": sample("e04")["text"], "later": sample("e05")["text"]}

    sent = client.post("/chat/wrong-order", data={"customer": MONITOR} | texts)
    page = client.get(sent.headers["location"]).text
    assert page.count('<div class="reply">') == 1
    assert "Code decided</dt><dd><strong>waiting" in page  # what happened first
    assert "Code decided</dt><dd><strong>refused" in page  # then, for both
    with pool.connection() as conn:
        rows = conn.execute("select seq, state, reply from events order by id")
        [(first, *one), (second, *other)] = rows.fetchall()
        [(status,)] = conn.execute(
            "select status from orders where tenant = 'bytekart' and order_id ="
            " 'ORD-2001'"
        )
    assert (first, second) == (2, 1)
    assert one == other and one[0] == "done"
    assert status == "shipped"  # "don't cancel" came later


@pytest.mark.parametrize("text", ["", "   ", "x" * 2001, "a\x00b"])
def test_a_text_that_cannot_be_sent(
    browser: Browser, pool: ConnectionPool, text: str
) -> None:
    client = browser("Rahim", "aurora")
    for button, fields in (
        ("send", {"text": text}),
        ("wrong-order", {"earlier": text, "later": "fine"}),
        ("wrong-order", {"earlier": "fine", "later": text}),
    ):
        answer = client.post(f"/chat/{button}", data={"customer": SAREE} | fields)
        assert answer.status_code == 400
        assert "Nothing was sent" in answer.text
    assert count(pool, "events") == 0


def test_text_from_outside_is_shown_as_text(browser: Browser) -> None:
    page = write(browser("Rahim", "aurora"), SAREE, "<script>alert(1)</script>")
    assert "&lt;script&gt;alert(1)" in page
    assert "<script" not in without_our_script(page)


def test_the_live_parts_hold_no_form(browser: Browser) -> None:
    client = browser("Rahim", "aurora")
    write(client, SAREE, sample("e01")["text"])
    live = client.get(f"/chat?customer={SAREE}&live=1").text
    assert "Refund ORD-2001: needs approval" in live
    assert "<form" not in live and "<input" not in live


def test_the_list_has_only_customers_of_the_samples() -> None:
    known = {(one["tenant"], one["from"]) for one in map(sample, all_ids())}
    assert {(o.customer.tenant, o.customer.phone) for o in INVENTED} == known


def all_ids() -> list[str]:
    return [f"e{number:02}" for number in range(1, 12)]
