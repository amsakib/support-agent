"""Checking an incoming message and saving it, once."""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

import psycopg
from psycopg.rows import class_row
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field

from support_agent.orders.cleaning import TENANTS, parse_phone

MAX_TEXT = 2000  # characters. The longest sample has 100
RECENT_MESSAGES = 5  # before the current one
MAX_SEQ = 2**31 - 1  # what the column can hold


def _known_brand(value: str) -> str:
    if value not in TENANTS:
        raise ValueError(f"unknown brand, use one of: {', '.join(sorted(TENANTS))}")
    return value


def _one_phone_format(value: str) -> str:
    """The same function as for the orders, so both sides have one format."""
    phone = parse_phone(value)
    if phone is None:
        raise ValueError("not a Bangladeshi mobile number")
    return phone


def _storable(value: str) -> str:
    if "\x00" in value:
        raise ValueError("contains a zero character")  # Postgres cannot store it
    return value


class IncomingEvent(BaseModel):
    """One line of events.jsonl. Fields that we do not know are ignored."""

    event_id: Annotated[
        str, Field(min_length=1, max_length=100), AfterValidator(_storable)
    ]
    tenant: Annotated[str, AfterValidator(_known_brand)]
    phone: Annotated[str, Field(alias="from"), AfterValidator(_one_phone_format)]
    seq: Annotated[int, Field(ge=1, le=MAX_SEQ)]
    sent_at: AwareDatetime  # without a time zone it is refused
    text: Annotated[
        str, Field(min_length=1, max_length=MAX_TEXT), AfterValidator(_storable)
    ]


@dataclass(frozen=True)
class StoredEvent:
    id: int
    tenant: str
    event_id: str
    phone: str = field(repr=False)  # never in a log
    seq: int
    sent_at: datetime
    body: str = field(repr=False)
    state: str  # received, waiting, done
    policy_version: int | None
    reply: str | None = field(repr=False)
    actions: list[dict[str, Any]] | None = field(repr=False)


COLUMNS = ", ".join(StoredEvent.__dataclass_fields__)


class Admission(StrEnum):
    NEW = "new"
    ANSWERED = "answered"  # handled before: return its reply, run nothing
    RUNNING = "running"  # known, but without a reply yet
    CONFLICT = "conflict"  # the ID belongs to another message


@dataclass(frozen=True)
class Limits:
    """New messages in one minute."""

    per_sender: int
    in_total: int


@dataclass(frozen=True)
class Accepted:
    admission: Admission
    event: StoredEvent | None  # None on a conflict, so nobody can return its reply


def accept(conn: psycopg.Connection, event: IncomingEvent) -> Accepted:
    """Save the message, or find the one that has its ID.

    The unique key decides, not a look beforehand. When two copies arrive at once,
    the second insert waits for the first transaction, then inserts nothing."""
    saved = _one(
        conn,
        "insert into events (tenant, event_id, phone, seq, sent_at, body, state)"
        " values (%s, %s, %s, %s, %s, %s, 'received')"
        f" on conflict (tenant, event_id) do nothing returning {COLUMNS}",
        [
            event.tenant,
            event.event_id,
            event.phone,
            event.seq,
            event.sent_at,
            event.text,
        ],
    )
    if saved is not None:
        return Accepted(Admission.NEW, saved)

    known = _one(
        conn,
        f"select {COLUMNS} from events where tenant = %s and event_id = %s",
        [event.tenant, event.event_id],
    )
    assert known is not None  # events are never deleted
    if (known.phone, known.body) != (event.phone, event.text):
        # Whoever guessed the ID must not get the other customer's reply
        return Accepted(Admission.CONFLICT, None)
    answered = known.reply is not None
    return Accepted(Admission.ANSWERED if answered else Admission.RUNNING, known)


def too_many(conn: psycopg.Connection, event: StoredEvent, limits: Limits) -> bool:
    """Has this customer, or everybody together, sent more in the last minute than we
    want to pay a model for? Ask after `accept`: the event itself counts, and an event
    that we know already never gets here, so sending again is always allowed.

    Messages that arrive at the same moment do not see each other yet, so a few more
    can get through. This is a limit on cost, not on money that is paid."""
    of_sender, in_total = conn.execute(
        "select count(*) filter (where tenant = %s and phone = %s), count(*)"
        " from events where received_at > now() - interval '1 minute'",
        [event.tenant, event.phone],
    ).fetchone()
    return of_sender > limits.per_sender or in_total > limits.in_total


def read_event(conn: psycopg.Connection, event_id: int) -> StoredEvent:
    event = _one(conn, f"select {COLUMNS} from events where id = %s", [event_id])
    assert event is not None  # events are never deleted
    return event


def find_event(
    conn: psycopg.Connection, event_id: int, *, tenants: Collection[str]
) -> StoredEvent | None:
    """For the staff pages. None when it does not exist, and also when it belongs to a
    brand this person may not see."""
    return _one(
        conn,
        f"select {COLUMNS} from events where id = %s and tenant = any(%s)",
        [event_id, list(tenants)],
    )


def messages_of(conn: psycopg.Connection, tenant: str, phone: str) -> list[StoredEvent]:
    """Everything a customer has written to this brand, in their order."""
    with conn.cursor(row_factory=class_row(StoredEvent)) as cursor:
        return cursor.execute(
            f"select {COLUMNS} from events where tenant = %s and phone = %s"
            " order by seq, id",
            [tenant, phone],
        ).fetchall()


def recent_texts(conn: psycopg.Connection, event_id: int) -> list[str]:
    """The customer's own words around this event, oldest first: the event itself and
    the last few messages of the past day. Not a message that has not had its turn."""
    rows = conn.execute(
        "select other.body from events this join events other"
        " on other.tenant = this.tenant and other.phone = this.phone"
        " where this.id = %s and (other.id = this.id or (other.state <> 'received'"
        "  and other.received_at > now() - interval '1 day'))"
        " order by other.id = this.id desc, other.id desc limit %s",
        [event_id, RECENT_MESSAGES + 1],
    ).fetchall()
    return [body for (body,) in reversed(rows)]


def recent_exchanges(
    conn: psycopg.Connection, event: StoredEvent, without: list[int]
) -> list[dict[str, str]]:
    """The last few messages of the past day with our replies, oldest first. So the
    agent understands "cancel it"."""
    rows = conn.execute(
        "select body, reply from events where tenant = %s and phone = %s"
        " and state <> 'received' and id <> all(%s)"
        " and received_at > now() - interval '1 day' order by id desc limit %s",
        [event.tenant, event.phone, without, RECENT_MESSAGES],
    ).fetchall()
    return [{"message": body, "reply": reply} for body, reply in reversed(rows)]


def previous_actions(
    conn: psycopg.Connection, event: StoredEvent, without: list[int]
) -> list[dict[str, Any]]:
    """What we did about the message that this customer wrote before, in the past day."""
    row = conn.execute(
        "select actions from events where tenant = %s and phone = %s"
        " and state <> 'received' and id <> all(%s)"
        " and received_at > now() - interval '1 day' order by id desc limit 1",
        [event.tenant, event.phone, without],
    ).fetchone()
    return (row[0] or []) if row else []


def events_after(
    conn: psycopg.Connection, event: StoredEvent, seq: int
) -> list[StoredEvent]:
    """This customer's messages with a higher `seq` than the given one, in order."""
    with conn.cursor(row_factory=class_row(StoredEvent)) as cursor:
        return cursor.execute(
            f"select {COLUMNS} from events"
            " where tenant = %s and phone = %s and seq > %s order by seq, id",
            [event.tenant, event.phone, seq],
        ).fetchall()


def _one(conn: psycopg.Connection, query: str, params: list[Any]) -> StoredEvent | None:
    with conn.cursor(row_factory=class_row(StoredEvent)) as cursor:
        return cursor.execute(query, params).fetchone()
