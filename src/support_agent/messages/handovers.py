"""Giving a message to a person."""

import psycopg
from psycopg.types.json import Jsonb

from support_agent import audit
from support_agent.messages.intake import read_event
from support_agent.messages.ordering import settle
from support_agent.messages.replies import guess_language, text


def hand_over(
    conn: psycopg.Connection,
    *,
    tenant: str,
    event: int,
    reason: str,
    order_id: str | None = None,
) -> None:
    """One ticket for one message. The first reason stays, the audit log has all."""
    conn.execute(
        "insert into handovers (tenant, event, order_id, reason)"
        " values (%s, %s, %s, %s) on conflict (event) do nothing",
        [tenant, event, order_id, reason],
    )


def hand_over_one_held(conn: psycopg.Connection) -> bool:
    """An action has waited long enough for the message before it. Give it to a person
    and stop waiting for that message. False when there is none.

    Not while this customer has a run: it may be the one that closes the gap."""
    row = conn.execute(
        "select events.id from events join customers using (tenant, phone)"
        " where state = 'waiting' and wait_until <= now() and run_event is null"
        " order by wait_until, seq limit 1 for update of customers skip locked"
    ).fetchone()
    if row is None:
        return False
    event = read_event(conn, row[0])  # again, now that the customer is locked
    if event.state != "waiting":
        return True

    # The type of the action stays. If the missing message arrives now, it is late
    actions = [
        action | {"result": "needs_human"} if action["result"] == "waiting" else action
        for action in event.actions or []
    ]
    order_id = next((a["order_id"] for a in actions if "order_id" in a), None)
    conn.execute(
        "update events set state = 'done', reply = %s, actions = %s,"
        " wait_until = null where id = %s",
        [
            text(guess_language(event.body), "gave_up_waiting"),
            Jsonb(actions),
            event.id,
        ],
    )
    conn.execute(
        "update customers set last_seq = greatest(last_seq, %s)"
        " where tenant = %s and phone = %s",
        [event.seq, event.tenant, event.phone],
    )
    settle(conn, event)
    reason = "an earlier message is missing"
    hand_over(
        conn, tenant=event.tenant, event=event.id, reason=reason, order_id=order_id
    )
    audit.record(
        conn,
        tenant=event.tenant,
        event=event.id,
        actor_type="worker",
        actor="hand_over_one_held",
        decision="handed_over",
        inputs={"why": reason, "seq": event.seq, "actions": actions},
        policy_version=event.policy_version,
    )
    return True
