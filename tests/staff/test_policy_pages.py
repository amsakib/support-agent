"""Policy versions: what is saved is what a person ticked, and nothing else."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import Browser
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from support_agent.agent.policy_suggester import Suggestion, SuggestionFailed

TEXT = "# ByteKart\n- Cancellation: only cash on delivery, before packing.\n"


class FakeSuggester:
    def __init__(self, answer: Suggestion | SuggestionFailed) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def suggest(self, policy: str) -> Suggestion:
        self.asked.append(policy)
        if isinstance(self.answer, SuggestionFailed):
            raise self.answer
        return self.answer


FOUND = Suggestion(
    cancel_until="packed",
    cancel_payment="COD",
    cancel_lines=("- Cancellation: only cash on delivery, before packing.",),
    model="maker/model",
    cost_usd=0.0002,
)


def policies(pool: ConnectionPool, tenant: str = "bytekart") -> list[dict[str, Any]]:
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "select * from policies where tenant = %s order by version", [tenant]
        ).fetchall()


def audit_rows(pool: ConnectionPool) -> list[dict[str, Any]]:
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "select * from audit_log where decision like 'policy%' order by id"
        ).fetchall()


def save(client: TestClient, tenant: str = "bytekart", **fields: Any) -> Any:
    form = {"body": TEXT, "after": 1} | fields
    return client.post(f"/policies/{tenant}", data=form)


BOTH = {
    "cancel_until": "packed",
    "cancel_payment": "COD",
    "cancel_checked": "true",
    "address_until": "shipped",
    "address_checked": "true",
}


def test_a_new_version_with_ticked_settings(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Karim", "bytekart")
    answer = save(client, **BOTH)
    assert (answer.status_code, answer.headers["location"]) == (
        303,
        "/policies?saved=1",
    )
    old, new = policies(pool)
    assert (new["version"], new["body"], new["created_by"]) == (2, TEXT, "Karim")
    assert (new["cancel_until"], new["cancel_payment"]) == ("packed", "COD")
    assert new["address_until"] == "shipped"
    assert (old["cancel_until"], old["cancel_payment"]) == ("shipped", "any")
    [row] = audit_rows(pool)
    assert (row["actor_type"], row["actor"]) == ("approver", "Karim")
    assert (row["decision"], row["policy_version"]) == ("policy_added", 2)
    assert row["inputs"]["cancel_until"] == "packed"


def test_a_setting_without_a_tick_stays_empty(
    browser: Browser, pool: ConnectionPool
) -> None:
    """Also when a value was chosen, or suggested and overlooked."""
    client = browser("Karim", "bytekart")
    chosen = {"cancel_until": "delivered", "cancel_payment": "any"}
    assert save(client, **chosen, address_until="delivered").status_code == 303
    new = policies(pool)[-1]
    assert (new["cancel_until"], new["cancel_payment"]) == (None, None)
    assert new["address_until"] is None
    assert "Always ask a human" in client.get("/policies/bytekart/2").text


def test_the_form_starts_with_the_old_text_but_without_its_settings(
    browser: Browser,
) -> None:
    page = browser("Karim", "bytekart").get("/policies/bytekart/new").text
    assert "Address change: only before shipping" in page
    assert re.findall(r'<option value="([^"]*)" selected', page) == ["", "", ""]
    assert " checked>" not in page
    # Without a model there is no button for a suggestion, and the form still works
    assert "Suggest settings" not in page


def test_a_new_version_changes_a_cancellation_without_a_restart(
    browser: Browser, pool: ConnectionPool
) -> None:
    """The same shipped order, before and after. Both versions are in the audit log."""
    client = browser("Karim", "bytekart")
    ask = {
        "tenant": "bytekart",
        "from": "+8801711000003",
        "text": "cancel my monitor order ORD-2001",
    }

    def cancel(number: int) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        event = ask | {"event_id": f"p{number}", "seq": number, "sent_at": now}
        return client.post("/webhook", json=event).json()

    before = cancel(1)
    until_delivery = {"cancel_until": "delivered", "cancel_payment": "any"}
    assert save(client, **until_delivery, cancel_checked="true").status_code == 303
    after = cancel(2)
    results = [
        (one["policy_version"], one["actions"][0]["result"]) for one in (before, after)
    ]
    assert results == [(1, "refused"), (2, "cancelled")]
    with pool.connection() as conn:
        versions = conn.execute(
            "select distinct policy_version from audit_log where event is not null"
            " order by 1"
        ).fetchall()
    assert versions == [(1,), (2,)]


def test_a_suggestion_is_shown_with_its_lines_and_ticks_nothing(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Karim", "bytekart")
    client.app.state.suggester = fake = FakeSuggester(FOUND)
    assert "Suggest settings" in client.get("/policies/bytekart/new").text
    windows = TEXT.replace("\n", "\r\n")  # what a browser sends
    answer = client.post(
        "/policies/bytekart/suggest",
        data={"body": windows, "after": 1, "address_until": "shipped"},
    )
    assert answer.status_code == 200
    assert fake.asked == [TEXT]
    chosen = re.findall(r'<option value="([^"]*)" selected', answer.text)
    assert chosen == ["packed", "COD", ""]
    assert "<mark>- Cancellation: only cash on delivery" in answer.text
    assert " checked>" not in answer.text
    assert len(policies(pool)) == 1  # nothing is saved yet
    [row] = audit_rows(pool)
    assert (row["actor_type"], row["model"]) == ("model", "maker/model")
    assert row["inputs"]["asked_by"] == "Karim"

    # The saved text can be compared with the text that the model has read
    save(client, body=windows, **BOTH)
    suggested, added = audit_rows(pool)
    assert suggested["inputs"]["text"] == added["inputs"]["text"]


def test_without_an_answer_of_the_model_the_form_still_works(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Karim", "bytekart")
    client.app.state.suggester = FakeSuggester(SuggestionFailed("timeout"))
    form = {"body": "my new text", "after": 1}
    answer = client.post("/policies/bytekart/suggest", data=form)
    assert answer.status_code == 200
    assert "gave no suggestion (timeout)" in answer.text
    assert "my new text" in answer.text  # nothing that was typed is lost
    client.app.state.suggester = None
    answer = client.post("/policies/bytekart/suggest", data=form)
    assert "There is no model here" in answer.text
    assert audit_rows(pool) == []
    assert save(client).status_code == 303


@pytest.mark.parametrize(
    ("status", "fields"),
    [
        (400, {"body": "  \r\n "}),
        (400, {"cancel_checked": "true"}),
        (400, {"cancel_checked": "true", "cancel_until": "packed"}),
        (400, {"address_checked": "true"}),
        (400, {"starts": "tomorrow"}),
        (409, {"starts": "2026-10-01T00:00"}),  # in the past
        (409, {"after": 7}),
        (422, {"cancel_until": "yes", "cancel_checked": "true"}),
        (422, {"address_until": "placed", "address_checked": "true"}),
        (422, {"body": "x" * 20_001}),
    ],
)
def test_wrong_input_saves_nothing(
    browser: Browser, pool: ConnectionPool, status: int, fields: dict[str, Any]
) -> None:
    answer = save(browser("Karim", "bytekart"), **fields)
    assert answer.status_code == status
    if status != 422:
        assert "Nothing was saved" in answer.text
        # What was ticked and typed is still there
        ticks = sum(name.endswith("_checked") for name in fields)
        assert answer.text.count(" checked>") == ticks
    assert len(policies(pool)) == 1
    assert audit_rows(pool) == []


def test_a_later_start_and_then_nothing_before_it(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Karim", "bytekart")
    assert save(client, starts="2030-01-01T00:00").status_code == 303
    assert policies(pool)[-1]["effective_from"].isoformat().startswith("2029-12-31T18")
    late = save(client, after=2)
    assert late.status_code == 409 and "not before the version" in late.text
    assert save(client, after=2, starts="2030-01-01T00:00").status_code == 303


def test_two_people_at_once(browser: Browser, pool: ConnectionPool) -> None:
    clients = [browser("Karim", "bytekart"), browser("Rahim", "bytekart")]
    with ThreadPoolExecutor(2) as threads:
        answers = list(threads.map(save, clients))
    assert sorted(one.status_code for one in answers) == [303, 409]
    [loser] = [one for one in answers if one.status_code == 409]
    winner = policies(pool)[-1]["created_by"]
    assert f"{winner} has saved version 2 in the meantime" in loser.text
    assert len(policies(pool)) == 2
    assert len(audit_rows(pool)) == 1


def test_only_the_persons_own_brands(browser: Browser, pool: ConnectionPool) -> None:
    client = browser("Karim", "bytekart")
    client.app.state.suggester = fake = FakeSuggester(FOUND)
    page = client.get("/policies").text
    assert "ByteKart" in page and "Aurora" not in page
    for tenant in ("aurora", "nobody"):
        for path in ("new", "1"):
            assert client.get(f"/policies/{tenant}/{path}").status_code == 404
        assert save(client, tenant).status_code == 404
        form = {"body": TEXT, "after": 1}
        answer = client.post(f"/policies/{tenant}/suggest", data=form)
        assert answer.status_code == 404
    assert client.get("/policies/bytekart/2").status_code == 404
    assert fake.asked == []
    assert len(policies(pool, "aurora")) == 2


def test_it_needs_a_login_and_our_own_form(
    browser: Browser, pool: ConnectionPool
) -> None:
    stranger = browser()
    for path in ("/policies", "/policies/bytekart/new", "/policies/bytekart/1"):
        assert stranger.get(path).headers["location"] == "/login"
    assert save(stranger).headers["location"] == "/login"
    foreign = {"sec-fetch-site": "cross-site"}
    answer = browser("Karim", "bytekart").post(
        "/policies/bytekart", data={"body": TEXT, "after": 1}, headers=foreign
    )
    assert answer.status_code == 403
    assert len(policies(pool)) == 1


def test_the_text_is_shown_as_text(browser: Browser) -> None:
    client = browser("Karim", "bytekart")
    save(client, body="</textarea><script>alert(1)</script>")
    for path in ("new", "2"):
        page = client.get(f"/policies/bytekart/{path}").text
        assert "<script>alert" not in page and "&lt;script&gt;" in page
