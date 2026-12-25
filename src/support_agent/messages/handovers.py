"""Giving a message to a person, and what that person does with it."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

import psycopg
from psycopg.rows import class_row
from psycopg.types.json import Jsonb

from support_agent import audit
from support_agent.messages.intake import read_event
from support_agent.messages.ordering import settle
from support_agent.messages.replies import guess_language, text


@dataclass(frozen=True)
class Handover:
    id: int
    tenant: str
    event: int
    order_id: str | None
    reason: str
    state: str  # open, closed
    closed_by: str | None
    closed_at: datetime | None
    note: str | None


COLUMNS = ", ".join(Handover.__dataclass_fields__)


class Closing(StrEnum):
    DONE = "done"
    NOT_FOUND = "not_found"  # also when it belongs to a brand this person may not see
    NOTE_REQUIRED = "note_required"
    ALREADY_CLOSED = "already_closed"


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


def list_handovers(
    conn: psycopg.Connection,
    state: str,
    *,
    tenants: Collection[str],
    latest: int | None = None,
) -> list[Handover]:
    """The oldest first, or the `latest` ones with the last closed first."""
    order = "closed_at desc, id" if latest else "id"
    with conn.cursor(row_factory=class_row(Handover)) as cursor:
        return cursor.execute(
            f"select {COLUMNS} from handovers where state = %s and tenant = any(%s)"
            f" order by {order} limit %s",
            [state, list(tenants), latest],
        ).fetchall()


def handovers_of(conn: psycopg.Connection, events: Collection[int]) -> list[Handover]:
    """The tickets of these messages, open and closed, the oldest message first."""
    with conn.cursor(row_factory=class_row(Handover)) as cursor:
        return cursor.execute(
            f"select {COLUMNS} from handovers where event = any(%s) order by event",
            [list(events)],
        ).fetchall()


def close(
    conn: psycopg.Connection,
    handover_id: int,
    *,
    by: str,
    tenants: Collection[str],
    note: str,
) -> tuple[Closing, Handover | None]:
    """What came of it, and the ticket as it is now. Like a decision about a refund:
    one update that names the state it starts from, so only the first person closes it."""
    note = note.strip()
    with conn.transaction(), conn.cursor(row_factory=class_row(Handover)) as cursor:
        closed = cursor.execute(
            "update handovers set state = 'closed', closed_by = %s, closed_at = now(),"
            " note = %s where id = %s and tenant = any(%s) and state = 'open'"
            f" and %s <> '' returning {COLUMNS}",
            [by, note, handover_id, list(tenants), note],
        ).fetchone()
        if closed is None:
            found = cursor.execute(
                f"select {COLUMNS} from handovers where id = %s and tenant = any(%s)",
                [handover_id, list(tenants)],
            ).fetchone()
            if found is None:
                return Closing.NOT_FOUND, None
            if found.state == "open":
                return Closing.NOTE_REQUIRED, found
            return Closing.ALREADY_CLOSED, found
        audit.record(
            conn,
            tenant=closed.tenant,
            event=closed.event,
            actor_type="approver",
            actor=by,
            decision="handover_closed",
            inputs={"note": note, "order_id": closed.order_id},
        )
        return Closing.DONE, closed
