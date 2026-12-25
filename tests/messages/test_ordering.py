import psycopg
import pytest
from rows import add_event

from support_agent.messages.intake import StoredEvent, read_event
from support_agent.messages.ordering import (
    has_gap,
    held_messages,
    is_late,
    settle,
)


def add(
    conn: psycopg.Connection, seq: int, state: str = "received", **more
) -> StoredEvent:
    name = more.pop("event_id", f"s{seq}")
    return read_event(
        conn, add_event(conn, event_id=name, seq=seq, state=state, **more)
    )


def set_last_seq(conn: psycopg.Connection, last_seq: int) -> None:
    conn.execute(
        "insert into customers (tenant, phone, last_seq)"
        " values ('aurora', '+8801711000001', %s)",
        [last_seq],
    )


@pytest.mark.parametrize(
    ("last_seq", "seq", "expected"),
    [(0, 1, False), (0, 2, True), (3, 4, False), (3, 5, True), (3, 3, False)],
)
def test_has_gap(
    conn: psycopg.Connection, last_seq: int, seq: int, expected: bool
) -> None:
    set_last_seq(conn, last_seq)
    assert has_gap(conn, add(conn, seq)) is expected


def test_a_customer_we_do_not_know_yet_starts_at_one(conn: psycopg.Connection) -> None:
    assert not has_gap(conn, add(conn, 1))
    assert has_gap(conn, add(conn, 2))


@pytest.mark.parametrize(
    ("last_seq", "states", "expected"),
    [
        (0, {1: "done"}, 1),
        (0, {1: "done", 2: "done"}, 2),
        (0, {1: "done", 3: "done"}, 1),  # 2 is missing
        (0, {2: "done"}, 0),  # a question answered before its turn
        (0, {1: "done", 2: "waiting", 3: "done"}, 1),
        (0, {1: "done", 2: "received", 3: "done"}, 1),
        (5, {1: "done"}, 5),  # never backwards
    ],
)
def test_settle(
    conn: psycopg.Connection, last_seq: int, states: dict[int, str], expected: int
) -> None:
    set_last_seq(conn, last_seq)
    events = [add(conn, seq, state) for seq, state in states.items()]
    assert settle(conn, events[0]) == expected
    assert conn.execute("select last_seq from customers").fetchall() == [(expected,)]


@pytest.mark.parametrize(
    ("arrives", "others", "expected"),
    [
        (1, {2: "waiting"}, [2]),
        (1, {2: "waiting", 3: "waiting"}, [2, 3]),
        (1, {2: "done", 3: "waiting"}, [3]),  # 2 was only a question
        (1, {3: "waiting"}, []),  # 2 is still missing
        (1, {2: "waiting", 4: "waiting"}, [2]),
        (1, {2: "received", 3: "waiting"}, []),  # 3 belongs to the run of 2
        (2, {3: "waiting"}, []),  # it has a gap itself
        (1, {}, []),
    ],
)
def test_held_messages(
    conn: psycopg.Connection,
    arrives: int,
    others: dict[int, str],
    expected: list[int],
) -> None:
    for seq in reversed(others):  # arrived in the wrong order
        add(conn, seq, others[seq])
    held = held_messages(conn, add(conn, arrives))
    assert [event.seq for event in held] == expected


@pytest.mark.parametrize(
    "actions",
    [
        [],  # "don't cancel" needs no tool
        [{"type": "change_address", "result": "refused"}],
        [{"type": "handover_to_human", "result": "handed_over"}],
    ],
)
def test_is_late_after_a_later_answer(
    conn: psycopg.Connection, actions: list[dict[str, str]]
) -> None:
    add(conn, 2, "done", actions=actions)
    assert is_late(conn, add(conn, 1))
    assert not is_late(conn, add(conn, 2, event_id="same seq"))
    assert not is_late(conn, add(conn, 3))


@pytest.mark.parametrize("state", ["waiting", "received"])
def test_a_later_message_without_its_final_answer_makes_nothing_late(
    conn: psycopg.Connection, state: str
) -> None:
    waits = [{"type": "cancel_order", "result": "waiting"}]
    add(conn, 2, state, actions=waits if state == "waiting" else [])
    assert not is_late(conn, add(conn, 1))


@pytest.mark.parametrize("other", [{"tenant": "bytekart"}, {"phone": "+8801711000002"}])
def test_other_customers_and_brands_do_not_count(
    conn: psycopg.Connection, other: dict[str, str]
) -> None:
    add(conn, 2, "done", actions=[{"type": "cancel_order"}], **other)
    add(conn, 3, "waiting", **other)
    first = add(conn, 1, "done")
    assert not is_late(conn, first)
    assert held_messages(conn, first) == []
    set_last_seq(conn, 0)
    assert settle(conn, first) == 1
