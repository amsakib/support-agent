"""Each number, compared with a result that was worked out by hand."""

from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from rows import add_event, add_model_call, add_order, age

from support_agent import audit
from support_agent.monitoring.metrics import Numbers, numbers, worker_is_alive
from support_agent.refunds import states

ALL = ["aurora", "bytekart", "greenleaf"]


def answered(conn: psycopg.Connection, number: int, **more: Any) -> int:
    """A message with a reply after `number` seconds."""
    tenant = more.pop("tenant", "aurora")
    event = add_event(conn, tenant, f"e{number}", seq=number, state="done", **more)
    conn.execute(
        "update events set latency_ms = %s where id = %s", [number * 1000, event]
    )
    return event


def refund(conn: psycopg.Connection, order_id: str, state: str, event: int) -> None:
    states.create_refund(
        conn,
        add_order(conn, 6800, order_id=order_id),
        reason="damaged",
        event=event,
        policy_version=1,
        automatic=False,
        photo_required=False,
    )
    conn.execute("update refunds set state = %s where order_id = %s", [state, order_id])


def test_nothing_happened(conn: psycopg.Connection) -> None:
    assert numbers(conn, ALL) == [Numbers(name) for name in ALL]
    assert numbers(conn, ALL)[0].cost_per_message == 0
    assert numbers(conn, ALL)[0].fallback_percent == 0
    assert numbers(conn, []) == []


def test_messages_and_speed(conn: psycopg.Connection) -> None:
    for number in range(1, 21):  # 1 to 20 seconds
        answered(conn, number)
    add_event(conn, "aurora", "e21", seq=21)  # no reply yet, so no time either
    [one] = numbers(conn, ["aurora"])
    assert one.messages == 21
    assert one.median_ms == 10_000  # half of the 20 were as fast or faster
    assert one.p95_ms == 19_000  # 19 of 20


def test_cost_and_fallback(conn: psycopg.Connection) -> None:
    first, second = answered(conn, 1), answered(conn, 2)
    answered(conn, 3)  # without any model
    add_model_call(conn, first, cost_usd=0.002)
    add_model_call(conn, first, cost_usd=0.001)
    add_model_call(conn, second, cost_usd=None, outcome="timeout")
    # Twice for the same message counts once
    add_model_call(conn, second, cost_usd=0.003, is_fallback=True)
    add_model_call(conn, second, cost_usd=0.003, is_fallback=True)
    [one] = numbers(conn, ["aurora"])
    assert one.cost_usd == pytest.approx(0.009)
    assert one.cost_per_message == pytest.approx(0.003)
    assert one.timeouts == 1
    assert one.fallback == 1
    assert one.fallback_percent == pytest.approx(100 / 3)


def test_failures(conn: psycopg.Connection) -> None:
    def replied(event: int, decision: str, why: str | None) -> None:
        audit.record(
            conn,
            tenant="aurora",
            event=event,
            actor_type="code",
            actor="finish",
            decision=decision,
            inputs={"why": why},
        )

    replied(answered(conn, 1), "replied", None)
    replied(answered(conn, 2), "handed_over", "no model could answer")
    asked = answered(conn, 3)  # the customer wanted a person. That is no failure
    replied(asked, "replied", None)
    audit.record(
        conn,
        tenant="aurora",
        event=asked,
        actor_type="code",
        actor="handover_to_human",
        decision="handed_over",
        inputs={"step": 0},
    )
    for step, result in enumerate(("invalid", "invalid", "refused")):
        conn.execute(
            "insert into tool_results (run_event, step, tool, arguments, result)"
            " values (%s, %s, 'cancel_order', '{}', %s)",
            [asked, step, Jsonb({"result": result})],
        )
    [one] = numbers(conn, ["aurora"])
    assert (one.no_answer, one.refused_calls) == (1, 2)


def test_refunds_that_wait_count_however_old_they_are(conn: psycopg.Connection) -> None:
    events = [answered(conn, number) for number in range(1, 5)]
    refund(conn, "ORD-1", "needs_approval", events[0])
    refund(conn, "ORD-2", "needs_approval", events[1])
    refund(conn, "ORD-3", "unresolved", events[2])
    refund(conn, "ORD-4", "paid", events[3])
    age(conn, events[1], 100)
    age(conn, events[2], 200)
    age(conn, events[3], 300)
    [one] = numbers(conn, ["aurora"])
    assert (one.to_approve, one.unresolved) == (2, 1)
    [oldest] = conn.execute(
        "select received_at from events where id = %s", [events[1]]
    ).fetchone()
    assert one.oldest_request == oldest
    assert one.messages == 1  # the other three are too old for this


def test_older_than_a_day_does_not_count(conn: psycopg.Connection) -> None:
    new, old = answered(conn, 1), answered(conn, 9)
    for event in (new, old):
        add_model_call(conn, event, is_fallback=True)
    age(conn, new, 23.9)
    age(conn, old, 24.1)
    [one] = numbers(conn, ["aurora"])
    assert (one.messages, one.p95_ms, one.fallback) == (1, 1000, 1)
    assert one.cost_usd == pytest.approx(0.001)


def test_brands_are_not_mixed(conn: psycopg.Connection) -> None:
    for tenant, cost in (("aurora", 0.001), ("bytekart", 0.002)):
        add_model_call(conn, answered(conn, 1, tenant=tenant), cost_usd=cost)
    found = {one.tenant: one for one in numbers(conn, ALL)}
    assert found["aurora"].cost_usd == pytest.approx(0.001)
    assert found["bytekart"].cost_usd == pytest.approx(0.002)
    assert found["greenleaf"] == Numbers("greenleaf")
    assert [one.tenant for one in numbers(conn, ["bytekart"])] == ["bytekart"]


def test_is_the_worker_alive(conn: psycopg.Connection) -> None:
    assert not worker_is_alive(conn, 45)
    conn.execute("insert into worker_status values ('worker', now())")
    assert worker_is_alive(conn, 45)
    conn.execute("update worker_status set seen_at = now() - interval '46 seconds'")
    assert not worker_is_alive(conn, 45)
