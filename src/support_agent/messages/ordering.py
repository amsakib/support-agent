"""The order of a customer's messages.

`seq` counts per customer and brand. `customers.last_seq` is the last one that is
settled: it and everything before it has been handled. A message further ahead than
the next one has a gap before it.

Call these functions while the customer's row is locked, so that the answer is still
true when you use it. `seq` never says that a message is a duplicate.
"""

import psycopg

from support_agent.messages.intake import StoredEvent, events_after


def has_gap(conn: psycopg.Connection, event: StoredEvent) -> bool:
    return event.seq > _last_seq(conn, event) + 1


def is_late(conn: psycopg.Connection, event: StoredEvent) -> bool:
    """Was a later message already answered? Then this one may be old news: "cancel it"
    can arrive after "don't cancel".

    Any answer counts, not only one with an action. "Don't cancel" asks for nothing, so
    it leaves no action behind. A later message that still waits does not count: its
    run comes after this one, or is the same one."""
    row = conn.execute(
        "select 1 from events"
        " where tenant = %s and phone = %s and seq > %s and state = 'done' limit 1",
        [event.tenant, event.phone, event.seq],
    ).fetchone()
    return row is not None


def held_messages(conn: psycopg.Connection, event: StoredEvent) -> list[StoredEvent]:
    """The waiting messages that `event` was missing for, in order. Its run handles
    them together with it. After another hole they stay where they are."""
    settled = _last_seq(conn, event)
    if event.seq > settled + 1:
        return []
    held = []
    last = max(settled, event.seq)
    for later in events_after(conn, event, settled):
        if later.id == event.id:
            continue
        if later.seq > last + 1 or later.state == "received":
            break  # a hole, or a message that gets its own run first
        last = max(last, later.seq)
        if later.state == "waiting":
            held.append(later)
    return held


def settle(conn: psycopg.Connection, event: StoredEvent) -> int:
    """Move `last_seq` forward over every finished message, up to the first hole.
    Call it after `event` got its final state. Returns the new value."""
    last = _last_seq(conn, event)
    for later in events_after(conn, event, last):
        if later.seq > last + 1 or later.state != "done":
            break
        last = later.seq
    conn.execute(
        "update customers set last_seq = %s where tenant = %s and phone = %s",
        [last, event.tenant, event.phone],
    )
    return last


def _last_seq(conn: psycopg.Connection, event: StoredEvent) -> int:
    row = conn.execute(
        "select last_seq from customers where tenant = %s and phone = %s",
        [event.tenant, event.phone],
    ).fetchone()
    return row[0] if row else 0
