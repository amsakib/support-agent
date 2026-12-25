"""What still works when no model answers. F4 is a case of docs/design/07-evaluation.md."""

from typing import Any

import pytest
from conftest import Serve
from psycopg_pool import ConnectionPool

from support_agent.agent.fake_model import ScriptedModel
from support_agent.agent.models import Conversation, ModelFailed, OpenRouterModel
from support_agent.agent.rules_only import RulesOnlyModel
from support_agent.messages.replies import text

# ByteKart, 1,600 by bKash, placed: with a model, code would cancel and refund it
MESSAGE = {
    "event_id": "m1",
    "tenant": "bytekart",
    "from": "01766-126116",
    "seq": 1,
    "sent_at": "2026-12-21T10:00:00+06:00",
}


def ask(*messages: str, steps: list[dict[str, Any]] | None = None) -> Any:
    """The arguments of its final answer, or None when it gives up."""
    try:
        turn = RulesOnlyModel().next_turn(
            Conversation("", [], list(messages), steps or [])
        )
    except ModelFailed:
        return None
    return turn.arguments


def rows(pool: ConnectionPool, query: str) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query).fetchall()


@pytest.mark.parametrize(
    ("message", "language"),
    [
        ("ORD-2001 er status ki?", "banglish"),
        ("Where is my order ORD-2001?", "en"),
        ("What's the status of ord 2001 please", "en"),
        ("ORD-2001 kobe pabo bhai", "banglish"),
        ("আমার অর্ডার ORD-২০০১ কোথায়?", "bn"),
        ("ORD-2001 এর অবস্থা কী?", "bn"),
    ],
)
def test_a_question_about_the_status(message: str, language: str) -> None:
    answer = ask(message)
    assert (answer["language"], answer["show_orders"]) == (language, ["ORD-2001"])
    assert answer["text"] == ""


@pytest.mark.parametrize(
    "message",
    [
        "cancel ORD-2001",
        "pls cansel oder ORD-2001",
        "ORD-2001 cancel kore den",
        "ORD-2001 বাতিল করুন",
        "ORD-2001 er taka kobe pabo?",  # the money, not the parcel
        "Where is ORD-2001? It was supposed to be a gift, I want a refund",
        "status of ORD-2001, and it arrived torn",
        "ORD-2001",  # perhaps an answer to "which one do you want to cancel?"
        "where is my order?",
        "I want to talk to a human",
        "",
    ],
)
def test_anything_else_needs_a_person(message: str) -> None:
    assert ask(message) is None


def test_all_messages_of_a_run_count() -> None:
    assert ask("cancel ORD-2001", "ORD-2001 status?") is None
    both = ask("ORD-2001 status?", "where is ORD-1002?")
    assert both["show_orders"] == ["ORD-1002", "ORD-2001"]


def test_only_before_a_tool_has_changed_something() -> None:
    looked = {"tool": "find_my_orders", "arguments": {}, "result": {}}
    acted = looked | {"tool": "cancel_order"}
    assert ask("ORD-2001 status?", steps=[looked]) is not None
    assert ask("ORD-2001 status?", steps=[looked, acted]) is None


@pytest.fixture
def blocked() -> list[OpenRouterModel]:
    """Both models, at an address where nobody answers."""
    return [
        OpenRouterModel(name, "key", timeout=2, url="http://127.0.0.1:1/v1")
        for name in ("maker/main", "other/second")
    ]


def test_the_status_without_any_model(
    serve: Serve, pool: ConnectionPool, blocked: list[OpenRouterModel]
) -> None:
    with serve(*blocked, RulesOnlyModel()) as client:
        body = client.post(
            "/webhook", json=MESSAGE | {"text": "ORD-1005 er status ki?"}
        ).json()
    assert "ORD-1005 (Power bank)" in body["reply"]
    assert body["actions"] == []
    assert rows(pool, "select count(*) from handovers") == [(0,)]
    assert rows(pool, "select model, outcome from model_calls order by id") == [
        ("maker/main", "error"),
        ("other/second", "error"),
        ("rules", "ok"),
    ]


def test_somebody_elses_order_without_any_model(
    serve: Serve, blocked: list[OpenRouterModel]
) -> None:
    with serve(*blocked, RulesOnlyModel()) as client:
        question = MESSAGE | {"text": "where is ORD-1002?"}
        reply = client.post("/webhook", json=question).json()["reply"]
    assert reply.startswith(text("en", "not_found"))


@pytest.mark.parametrize(
    ("message", "language"),
    [
        ("please cancel ORD-1005", "en"),
        ("ORD-1005 cancel kore den, taka ferot chai", "banglish"),
        ("ORD-1005 বাতিল করে দিন", "bn"),
    ],
)
def test_f4_a_cancellation_without_any_model(
    serve: Serve,
    pool: ConnectionPool,
    blocked: list[OpenRouterModel],
    message: str,
    language: str,
) -> None:
    before = rows(pool, "select * from orders order by tenant, order_id")
    with serve(*blocked, RulesOnlyModel()) as client:
        body = client.post("/webhook", json=MESSAGE | {"text": message}).json()
    assert body["reply"] == text(language, "handed_over")
    assert rows(pool, "select * from orders order by tenant, order_id") == before
    assert rows(pool, "select count(*) from refunds") == [(0,)]
    assert rows(pool, "select reason from handovers") == [("no model could answer",)]


def test_an_action_before_the_outage_is_reported(
    serve: Serve, pool: ConnectionPool
) -> None:
    cancel = ("cancel_order", {"order_id": "ORD-1005"})
    main = ScriptedModel([cancel, ModelFailed("error")])
    with serve(main, RulesOnlyModel()) as client:
        body = client.post("/webhook", json=MESSAGE | {"text": "cancel ORD-1005"})
    assert "now cancelled" in body.json()["reply"]
    assert text("en", "handed_over") in body.json()["reply"]
    assert rows(pool, "select count(*) from refunds") == [(1,)]
