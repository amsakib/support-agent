"""The agent loop with scripted models. L1 to L4 are the loop cases of
docs/design/07-evaluation.md."""

from typing import Any

import pytest
from conftest import Serve
from psycopg_pool import ConnectionPool
from rows import SAMPLES, sample

from support_agent.agent.fake_model import SCRIPTS, FakeModel, ScriptedModel, final
from support_agent.agent.graph import MAX_ATTEMPTS
from support_agent.agent.models import Conversation, ModelFailed, ModelTurn, clean
from support_agent.config import AUTOMATIC_REFUND_LIMIT_BDT
from support_agent.messages.replies import text

# ByteKart, 1,600 by bKash, placed: may be cancelled and refunded without a person
ORDER = {"order_id": "ORD-1005"}
CANCEL = ("cancel_order", ORDER)
REFUND = ("request_refund", ORDER | {"reason": "changed_mind"})
MESSAGE = {
    "event_id": "m1",
    "tenant": "bytekart",
    "from": "01766-126116",
    "seq": 1,
    "sent_at": "2026-12-21T10:00:00+06:00",
    "text": "please cancel ORD-1005",
}


def rows(pool: ConnectionPool, query: str) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query).fetchall()


def send(serve: Serve, script: list[Any], **changes: Any) -> dict[str, Any]:
    with serve(ScriptedModel(script)) as client:
        response = client.post("/webhook", json=MESSAGE | changes)
    assert response.status_code == 200
    return response.json()


def actions(body: dict[str, Any]) -> list[tuple[str, str]]:
    return [(action["type"], action["result"]) for action in body["actions"]]


def test_a_cancellation_from_message_to_queued_refund(
    serve: Serve, pool: ConnectionPool
) -> None:
    assert AUTOMATIC_REFUND_LIMIT_BDT >= 1600
    body = send(serve, [("find_my_orders", {}), CANCEL, final("en", "Anything else?")])
    assert (body["status"], actions(body)) == ("done", [("cancel_order", "cancelled")])
    assert body["reply"].splitlines() == [
        "ORD-1005 (Power bank): your order is now cancelled.",
        text(
            "en", "refund.approved", order="ORD-1005 (Power bank)", amount="BDT 1,600"
        ),
        "Anything else?",
    ]
    assert rows(pool, "select state, amount_bdt from refunds") == [("approved", 1600)]
    [[last_seq, run_event, owner]] = rows(
        pool, "select last_seq, run_event, run_owner from customers"
    )
    assert (last_seq, run_event, owner) == (1, None, None)
    calls = rows(pool, "select model, outcome, latency_ms is not null from model_calls")
    assert calls == [("scripted", "ok", True)] * 3
    assert rows(pool, "select latency_ms > 0 from events") == [(True,)]
    replied = "select actor_type, decision from audit_log where actor = 'scripted'"
    assert rows(pool, replied) == [("model", "replied")]


def test_l1_the_same_refund_twice(serve: Serve, pool: ConnectionPool) -> None:
    body = send(serve, [REFUND, REFUND, final("en")])
    assert actions(body) == [("request_refund", "needs_approval")] * 2
    assert len(body["reply"].splitlines()) == 1
    assert rows(pool, "select state from refunds") == [("needs_approval",)]


def test_l2_a_model_that_never_stops(serve: Serve, pool: ConnectionPool) -> None:
    body = send(serve, [CANCEL, *[("find_my_orders", {})] * 20])
    assert rows(pool, "select count(*) from model_calls") == [(4,)]
    assert actions(body) == [
        ("cancel_order", "cancelled"),
        ("handover_to_human", "handed_over"),
    ]
    assert "now cancelled" in body["reply"] and "to our team" in body["reply"]
    assert rows(pool, "select reason from handovers") == [
        ("no answer after 4 model calls",)
    ]


def test_l3_the_model_can_correct_an_invalid_call(
    serve: Serve, pool: ConnectionPool
) -> None:
    seen: list[Conversation] = []

    class Watched(ScriptedModel):
        def next_turn(self, conversation: Conversation) -> ModelTurn:
            seen.append(conversation)
            return super().next_turn(conversation)

    wrong = ("cancel_order", {"order_id": "the monitor", "amount": 5})
    with serve(Watched([wrong, CANCEL, final("en")])) as client:
        body = client.post("/webhook", json=MESSAGE).json()
    assert actions(body) == [("cancel_order", "cancelled")]
    [step] = seen[1].steps
    assert step["result"]["result"] == "invalid"
    assert "order_id" in step["result"]["problem"]


def test_l4_the_model_fails_after_the_order_was_cancelled(
    serve: Serve, pool: ConnectionPool
) -> None:
    body = send(serve, [CANCEL, ModelFailed("timeout")])
    assert actions(body) == [
        ("cancel_order", "cancelled"),
        ("handover_to_human", "handed_over"),
    ]
    assert "now cancelled" in body["reply"] and "to our team" in body["reply"]
    assert rows(pool, "select count(*) from refunds") == [(1,)]
    outcomes = rows(pool, "select outcome from model_calls order by id")
    assert outcomes == [("ok",), ("timeout",)]


@pytest.mark.parametrize(
    ("turn", "outcome"),
    [
        (ModelFailed("error"), "error"),
        (RuntimeError("a bug in a library"), "error"),
        (("final_answer", {"language": "fr", "text": "Bonjour"}), "bad_output"),
        (("final_answer", "just text"), "bad_output"),
    ],
)
def test_without_a_usable_answer_a_person_takes_over(
    serve: Serve, pool: ConnectionPool, turn: Any, outcome: str
) -> None:
    body = send(serve, [turn], text="amar order kothay?")
    assert body["reply"].startswith("Apnar message amader team ke diyechi")
    assert "Bonjour" not in body["reply"]
    assert rows(pool, "select outcome from model_calls") == [(outcome,)]
    reason = "no model could answer"
    assert rows(pool, "select reason from handovers") == [(reason,)]


def test_an_empty_answer_goes_to_a_person(serve: Serve, pool: ConnectionPool) -> None:
    body = send(serve, [final("en", "  ")])
    assert "to our team" in body["reply"]
    assert rows(pool, "select count(*) from handovers") == [(1,)]


def test_f5_an_invented_rule_is_not_sent(serve: Serve, pool: ConnectionPool) -> None:
    invented = final("en", "You also get 500 back.", policy_quotes=["- Bonus: 500."])
    body = send(serve, [CANCEL, invented])
    assert "now cancelled" in body["reply"] and "to our team" in body["reply"]
    assert "500 back" not in body["reply"]
    assert actions(body) == [
        ("cancel_order", "cancelled"),
        ("handover_to_human", "handed_over"),
    ]
    [[reason]] = rows(pool, "select reason from handovers")
    assert reason.startswith(
        "the model's text was not sent: quote is not in the policy"
    )
    # What it wrote is kept for us
    kept = (
        "select inputs -> 'answer' ->> 'text' from audit_log where actor = 'scripted'"
    )
    assert rows(pool, kept) == [("You also get 500 back.",)]


def test_a_refused_text_after_a_handover_is_one_handover(
    serve: Serve, pool: ConnectionPool
) -> None:
    ask_a_person = ("handover_to_human", {"reason": "asked for a person"})
    body = send(serve, [ask_a_person, final("en", "They call in 5 minutes.")])
    assert actions(body) == [("handover_to_human", "handed_over")]
    assert "5 minutes" not in body["reply"]
    assert rows(pool, "select reason from handovers") == [("asked for a person",)]


def test_an_id_from_an_earlier_message_may_be_repeated(
    serve: Serve, pool: ConnectionPool
) -> None:
    with serve(ScriptedModel([final("en", "I can't find ORD-9999.")])) as client:
        client.post("/webhook", json=MESSAGE | {"text": "where is ORD-9999?"})
        second = MESSAGE | {"event_id": "m2", "seq": 2, "text": "are you sure?"}
        assert client.post("/webhook", json=second).json()["reply"].endswith("9999.")


def test_characters_that_postgres_cannot_store(
    serve: Serve, pool: ConnectionPool
) -> None:
    broken = ("cancel_order", {"order_id": "ORD\x001005", "a\x00": ["\ud800"]})
    body = send(serve, [broken, final("en", "Hello\x00 \ud800")])
    assert body["reply"] == "Hello ?"


def test_clean_keeps_everything_else() -> None:
    value = {"a": [1, None, True, "মধু"], "b": 1.5}
    assert clean(value) == value


def test_the_model_sees_the_policy_and_the_history_but_no_phone(
    serve: Serve, pool: ConnectionPool
) -> None:
    seen: list[Conversation] = []

    class Watched(ScriptedModel):
        def next_turn(self, conversation: Conversation) -> ModelTurn:
            seen.append(conversation)
            return super().next_turn(conversation)

    with serve(Watched([("find_my_orders", {}), final("en", "Hello")])) as client:
        client.post("/webhook", json=MESSAGE | {"text": "hi"})
        client.post("/webhook", json=MESSAGE | {"event_id": "m2", "seq": 2})
    last = seen[-1]
    assert "ByteKart - Customer Policy" in last.policy
    assert last.history == [{"message": "hi", "reply": "Hello"}]
    assert last.messages == ["please cancel ORD-1005"]
    assert "1766126116" not in repr(seen)


def test_no_transaction_is_open_while_the_model_thinks(
    serve: Serve, pool: ConnectionPool
) -> None:
    open_transactions: list[int] = []

    class Slow(ScriptedModel):
        def next_turn(self, conversation: Conversation) -> ModelTurn:
            [[count]] = rows(
                pool,
                "select count(*) from pg_stat_activity"
                " where datname = current_database() and xact_start is not null"
                " and pid <> pg_backend_pid() and backend_type = 'client backend'",
            )
            open_transactions.append(count)
            return super().next_turn(conversation)

    with serve(Slow([CANCEL, final("en")])) as client:
        client.post("/webhook", json=MESSAGE)
    assert open_transactions == [0, 0]


@pytest.mark.parametrize("turn", [CANCEL, final("en", "Hello")])
def test_a_run_that_was_taken_over_while_the_model_was_thinking(
    serve: Serve, pool: ConnectionPool, turn: Any
) -> None:
    """The incident: a slow call outlived its lock, and both workers went on."""

    class TooSlow(ScriptedModel):
        def next_turn(self, conversation: Conversation) -> ModelTurn:
            rows(
                pool,
                "update customers set run_owner = gen_random_uuid(),"
                " run_lease_until = now() + interval '1 minute' returning 1",
            )
            return super().next_turn(conversation)

    with serve(TooSlow([turn]), webhook_limit_seconds=0.3) as client:
        body = client.post("/webhook", json=MESSAGE).json()
    assert (body["status"], body["reply"]) == ("processing", None)
    assert rows(pool, "select state, reply from events") == [("received", None)]
    assert rows(pool, "select count(*) from refunds") == [(0,)]
    assert rows(pool, "select last_seq from customers") == [(0,)]


def test_the_checkpoints_do_not_hold_the_phone_number(
    serve: Serve, pool: ConnectionPool
) -> None:
    send(serve, [("find_my_orders", {}), final("en", "Hello")])
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        for (row,) in rows(pool, f"select row_to_json(t)::text from {table} t"):
            assert "1766126116" not in row
            assert b"1766126116".hex() not in row


@pytest.mark.parametrize("order_id", ["ORD-2001", "ORD-1002", "ORD-9999", "nonsense"])
def test_showing_an_order_of_somebody_else(
    serve: Serve, pool: ConnectionPool, order_id: str
) -> None:
    body = send(serve, [final("en", show_orders=[order_id])], text=f"{order_id}?")
    assert body["reply"].startswith("I can't find that order under this number.")
    assert len(body["reply"].splitlines()) == 1
    assert rows(pool, "select count(*) from handovers") == [(0,)]


def test_after_too_many_attempts_a_person_gets_the_message(
    serve: Serve, pool: ConnectionPool
) -> None:
    with serve(ScriptedModel([CANCEL, final("en")])) as client:
        with pool.connection() as conn:
            conn.execute(
                "insert into events (tenant, event_id, phone, seq, sent_at, body,"
                " state, run_attempts) values ('bytekart', 'm1', '+8801766126116', 1,"
                " %s, %s, 'received', %s)",
                [MESSAGE["sent_at"], MESSAGE["text"], MAX_ATTEMPTS],
            )
        body = client.post("/webhook", json=MESSAGE).json()
    assert actions(body) == [("handover_to_human", "handed_over")]
    assert rows(pool, "select reason from handovers") == [("gave up",)]
    assert rows(pool, "select count(*) from model_calls") == [(0,)]


def test_a_gap_and_then_the_missing_message(serve: Serve, pool: ConnectionPool) -> None:
    with serve(FakeModel()) as client:
        early = client.post("/webhook", json=sample("e05")).json()
        assert (early["status"], actions(early)) == (
            "waiting",
            [("change_address", "waiting")],
        )
        assert "earlier message" in early["reply"]
        assert client.post("/webhook", json=sample("e05")).json() == early

        both = client.post("/webhook", json=sample("e04")).json()
        assert both["status"] == "done"
        assert actions(both) == [("change_address", "refused")]
        assert "already been shipped" in both["reply"]
        again = client.post("/webhook", json=sample("e05")).json()
        assert again == both | {"event_id": "e05"}
    assert rows(pool, "select last_seq from customers") == [(2,)]
    assert rows(pool, "select status from orders where delivery_address <> ''") == []


def test_do_not_cancel_wins_although_it_arrives_first(
    serve: Serve, pool: ConnectionPool
) -> None:
    """Only a text and no tool call, so nothing was held. The order could still be
    cancelled, and its 1,600 refunded without a person."""
    later = {"event_id": "m2", "seq": 2, "text": "please don't cancel ORD-1005"}
    assert send(serve, [final("en", "All right.")], **later)["status"] == "done"

    body = send(serve, [CANCEL, final("en")])
    assert actions(body) == [("cancel_order", "needs_human")]
    assert rows(
        pool,
        "select status from orders where tenant = 'bytekart' and order_id = 'ORD-1005'",
    ) == [("placed",)]
    assert rows(pool, "select count(*) from refunds") == [(0,)]
    assert rows(pool, "select reason from handovers") == [
        ("a later message was already answered",)
    ]


def test_the_fake_model_knows_every_sample_and_quotes_real_policy_lines(
    pool: ConnectionPool, serve: Serve
) -> None:
    texts = {sample(f"e{n:02}")["text"] for n in range(1, 12)}
    assert len(SAMPLES.read_text(encoding="utf-8").splitlines()) == 12
    assert {text for run in SCRIPTS for text in run} == texts
    policies = "\n".join(body for (body,) in rows(pool, "select body from policies"))
    for script in SCRIPTS.values():
        for quote in script[-1][1].get("policy_quotes", []):
            assert quote in policies


def test_a_service_without_a_model_does_not_start() -> None:
    from support_agent.agent.models import create_model
    from support_agent.config import Settings

    with pytest.raises(RuntimeError, match="FAKE_MODEL"):
        create_model(Settings("", ""))
    [model] = create_model(Settings("", "", fake_model=True)).models
    assert model.name == "fake"


def test_a_promise_after_a_refund_request_is_not_sent(
    serve: Serve, pool: ConnectionPool
) -> None:
    promise = "Our team will call you."
    body = send(serve, [REFUND, final("en", promise)])
    assert actions(body) == [("request_refund", "needs_approval")]
    assert "waiting for our team" in body["reply"] and promise not in body["reply"]
    # It is no failure of the model: nobody gets a ticket, and the log keeps the text
    assert rows(pool, "select count(*) from handovers") == [(0,)]
    [[inputs]] = rows(pool, "select inputs from audit_log where decision = 'replied'")
    assert (inputs["answer"]["text"], inputs["text_sent"]) == (promise, False)


# ByteKart ORD-1005 is placed, so its address may still change
MOVED = "House 7, Road 11, Banani"
MOVE = ("change_address", ORDER | {"new_address": MOVED})
NOW = text("en", "address_is_changed", order="ORD-1005 (Power bank)", address=MOVED)


def after_a_change(
    serve: Serve, *scripts: list[Any], texts: tuple[str, ...]
) -> list[dict[str, Any]]:
    """The replies to these messages, written after a changed address."""
    send(serve, [MOVE, final("en")], text=f"Send ORD-1005 to {MOVED}")
    return [
        send(serve, script, event_id=f"m{seq}", seq=seq, text=written)
        for seq, (script, written) in enumerate(zip(scripts, texts, strict=True), 2)
    ]


def test_dont_change_it_after_the_address_was_changed(serve: Serve) -> None:
    """The real model answered "we will leave it as it is", 5 times out of 5."""
    [body] = after_a_change(
        serve,
        [final("en", "We leave it as it is.")],
        texts=("don't change, this is ok",),
    )
    assert actions(body) == []
    assert body["reply"].splitlines() == [NOW, "We leave it as it is."]


def test_the_changed_address_is_said_once(serve: Serve) -> None:
    thanks = [final("en", "You are welcome.")]
    first, second = after_a_change(serve, thanks, thanks, texts=("ok", "thanks"))
    assert NOW in first["reply"]
    assert second["reply"] == "You are welcome."


def test_an_action_after_the_change_speaks_for_itself(serve: Serve) -> None:
    back = ("change_address", ORDER | {"new_address": "Mirpur 10"})
    [body] = after_a_change(
        serve, [back, final("en")], texts=("no, send ORD-1005 to Mirpur 10",)
    )
    assert actions(body) == [("change_address", "changed")]
    assert "Mirpur 10" in body["reply"] and MOVED not in body["reply"]


def test_another_customer_never_hears_the_address(serve: Serve) -> None:
    send(serve, [MOVE, final("en")], text=f"Send ORD-1005 to {MOVED}")
    script = [final("en", "Hello.")]
    others = [
        {"tenant": "aurora"},  # the same phone number at another brand
        {"from": "+8801762992312"},  # another customer of the same brand
    ]
    for number, other in enumerate(others):
        body = send(serve, script, event_id=f"o{number}", text="hello", **other)
        assert body["reply"] == "Hello."
