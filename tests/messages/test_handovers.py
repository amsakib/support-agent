"""D4 and D5 of docs/design/07-evaluation.md: the missing message never comes, or it
comes too late."""

from typing import Any

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from rows import add_event, load_export

from support_agent.messages.handovers import (
    Closing,
    close,
    hand_over,
    hand_over_one_held,
    list_handovers,
)
from support_agent.messages.intake import read_event
from support_agent.messages.ordering import is_late

HELD = [{"type": "cancel_order", "result": "waiting", "order_id": "ORD-1"}]


def add_held(
    conn: psycopg.Connection, seq: int = 2, since: str = "-1 second", **more: Any
) -> int:
    event = add_event(
        conn, event_id=f"s{seq}", seq=seq, state="waiting", actions=HELD, **more
    )
    conn.execute(
        "update events set wait_until = now() + %s::interval where id = %s",
        [since, event],
    )
    conn.execute(
        "insert into customers (tenant, phone) values ('aurora', '+8801711000001')"
        " on conflict do nothing"
    )
    return event


def last_seq(conn: psycopg.Connection) -> int:
    return conn.execute("select last_seq from customers").fetchone()[0]


def test_a_held_action_goes_to_a_person_after_the_wait(
    conn: psycopg.Connection,
) -> None:
    held = add_held(conn, body="cancel koren please")
    assert hand_over_one_held(conn)
    event = read_event(conn, held)
    assert event.state == "done"
    assert event.actions == [HELD[0] | {"result": "needs_human"}]
    assert event.reply is not None and "poucheni" in event.reply
    assert conn.execute("select event, order_id from handovers").fetchall() == [
        (held, "ORD-1")
    ]
    assert last_seq(conn) == 2  # nobody waits for message 1 any more
    assert not hand_over_one_held(conn)

    # And when message 1 does come, its own action must not simply happen
    assert is_late(conn, read_event(conn, add_event(conn, event_id="s1", seq=1)))


def test_not_before_the_time(conn: psycopg.Connection) -> None:
    add_held(conn, since="1 minute")
    assert not hand_over_one_held(conn)


def test_not_while_a_run_may_close_the_gap(conn: psycopg.Connection) -> None:
    add_held(conn)
    conn.execute("update customers set run_event = 99, run_lease_until = now()")
    assert not hand_over_one_held(conn)


def test_the_next_message_has_no_gap_afterwards(conn: psycopg.Connection) -> None:
    add_held(conn, seq=2)
    add_event(conn, event_id="s3", seq=3, state="done")  # a question, answered at once
    assert hand_over_one_held(conn)
    assert last_seq(conn) == 3


@pytest.mark.parametrize("workers", [2])
def test_two_workers_do_it_once(pool: ConnectionPool, workers: int) -> None:
    with pool.connection() as conn:
        load_export(conn)
        add_held(conn)
    with pool.connection() as one, pool.connection() as other:
        assert hand_over_one_held(one)
        assert not hand_over_one_held(other)  # skips the locked customer
    with pool.connection() as conn:
        assert conn.execute("select count(*) from audit_log").fetchone() == (1,)


# Closing


def test_a_person_closes_a_ticket_once(conn: psycopg.Connection) -> None:
    event = add_event(conn, "aurora")
    hand_over(conn, tenant="aurora", event=event, reason="wants a person")
    [ticket] = list_handovers(conn, "open", tenants=["aurora"])

    def close_it(by: str, tenants: list[str], note: str) -> Closing:
        return close(conn, ticket.id, by=by, tenants=tenants, note=note)[0]

    assert close_it("Karim", ["bytekart"], "called") == Closing.NOT_FOUND
    assert close_it("Karim", ["aurora"], " \n") == Closing.NOTE_REQUIRED
    assert list_handovers(conn, "open", tenants=["aurora"]) == [ticket]

    assert close_it("Rahim", ["aurora"], " called ") == Closing.DONE
    result, closed = close(conn, ticket.id, by="Karim", tenants=["aurora"], note="x")
    assert result == Closing.ALREADY_CLOSED
    assert closed is not None
    assert (closed.closed_by, closed.note) == ("Rahim", "called")
    assert list_handovers(conn, "closed", tenants=["aurora"], latest=5) == [closed]
    assert list_handovers(conn, "closed", tenants=["bytekart"], latest=5) == []

    rows = conn.execute(
        "select actor, inputs ->> 'note' from audit_log"
        " where decision = 'handover_closed'"
    ).fetchall()
    assert rows == [("Rahim", "called")]
