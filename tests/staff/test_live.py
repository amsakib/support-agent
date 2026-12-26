"""What static/staff.js asks for every 3 seconds. The script itself was tried by hand."""

import re

import pytest
from conftest import Browser
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool
from rows import sample

ADDRESSES = ["/queue?tab=needs&brand=", "/conversations/1", "/dashboard"]


@pytest.fixture(autouse=True)
def saree(browser: Browser) -> None:
    """A refund that waits, and a handover."""
    for event_id in ("e01", "e11"):
        assert browser().post("/webhook", json=sample(event_id)).status_code == 200


def live(client: TestClient, address: str) -> str:
    answer = client.get(address + ("&" if "?" in address else "?") + "live=1")
    assert answer.status_code == 200
    return answer.text


def parts(page: str) -> list[str]:
    return re.findall(r'id="([^"]+)"[^>]*? data-live', page)


@pytest.mark.parametrize("address", ADDRESSES)
def test_each_live_part_is_on_the_page_and_holds_no_form(
    browser: Browser, address: str
) -> None:
    client = browser("Rahim", "aurora")
    page, changing = client.get(address).text, live(client, address)
    assert parts(changing) and sorted(parts(changing)) == sorted(parts(page))
    for tag in ("<form", "<input", "<button", "<script", "<html"):
        assert tag not in changing, tag
    # The page tells the script where to ask
    assert f'data-address="{address.replace("&", "&amp;")}"' in page


def test_the_parts_have_the_same_text_as_the_page(browser: Browser) -> None:
    client = browser("Rahim", "aurora")
    page, changing = client.get("/conversations/1").text, live(client, ADDRESSES[1])
    for fact in (sample("e11")["text"], "Waiting for approval", "Asked for."):
        assert fact in page and fact in changing


@pytest.mark.parametrize("address", ADDRESSES)
def test_the_same_login_and_brands_as_the_page(browser: Browser, address: str) -> None:
    joined = address + ("&" if "?" in address else "?") + "live=1"
    stranger = browser().get(joined)
    assert (stranger.status_code, stranger.text) == (303, "")
    karim = browser("Karim", "bytekart").get(joined)
    assert "ORD-2001" not in karim.text and "0001" not in karim.text
    if address.startswith("/conversations"):
        assert karim.status_code == 404
    foreign = browser("Karim", "bytekart").get("/queue?brand=aurora&live=1")
    assert foreign.status_code == 404


def test_what_makes_the_page_offer_a_reload(
    browser: Browser, pool: ConnectionPool
) -> None:
    """The script compares this text with the one it started with."""
    client = browser("Rahim", "aurora")

    def forms() -> str:
        return re.search(r'data-forms="([^"]*)"', live(client, ADDRESSES[1]))[1]

    before = forms()
    # A new message alone does not: it appears in the chat, and Approve stops once
    changes = {"event_id": "new", "seq": 2, "text": "ORD-2001 status?"}
    browser().post("/webhook", json=sample("e02") | changes)
    with pool.connection() as conn:
        conn.execute("delete from handovers where event <> 2")
    assert forms() == before
    client.post("/refunds/1/reject", data={"note": "x"})
    rejected = forms()
    client.post("/handovers/1/close", data={"note": "x"})
    assert len({before, rejected, forms()}) == 3


def test_a_page_after_a_refused_form_knows_its_address(browser: Browser) -> None:
    """The browser is then at /refunds/1/reject, which cannot be asked again."""
    answer = browser("Rahim", "aurora").post("/refunds/1/reject")
    assert answer.status_code == 400
    assert 'data-address="/conversations/1"' in answer.text
