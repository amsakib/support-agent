import threading
from typing import Any

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from pydantic import ValidationError

from support_agent.messages.intake import (
    MAX_TEXT,
    Accepted,
    Admission,
    IncomingEvent,
    accept,
)

E06 = {
    "event_id": "e06",
    "tenant": "bytekart",
    "from": "+8801711000001",
    "seq": 1,
    "sent_at": "2026-12-21T10:07:00+06:00",
    "text": "ORD-2001 er status ki?",
}


def event(**changes: Any) -> IncomingEvent:
    return IncomingEvent.model_validate(E06 | changes)


def count_events(conn: psycopg.Connection) -> int:
    return conn.execute("select count(*) from events").fetchone()[0]


@pytest.mark.parametrize("phone", ["01711-000001", "8801711000001", "+8801711000001"])
def test_a_phone_gets_the_format_of_the_orders(phone: str) -> None:
    assert event(**{"from": phone}).phone == "+8801711000001"


def test_unknown_fields_are_ignored() -> None:
    assert event(channel="whatsapp") == event()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("tenant", "walmart"),
        ("tenant", "Aurora"),
        ("from", "+14155550100"),
        ("from", ""),
        ("seq", 0),
        ("seq", 2**31),
        ("seq", "first"),
        ("sent_at", "2026-12-21T10:07:00"),  # no time zone
        ("sent_at", "yesterday"),
        ("text", ""),
        ("text", "x" * (MAX_TEXT + 1)),
        ("text", "a\x00b"),
        ("event_id", ""),
        ("event_id", "a\x00b"),
        ("event_id", None),
    ],
)
def test_a_bad_value_is_refused_and_named(name: str, value: Any) -> None:
    with pytest.raises(ValidationError) as caught:
        event(**{name: value})
    assert [error["loc"] for error in caught.value.errors()] == [(name,)]


@pytest.mark.parametrize("name", list(E06))
def test_every_field_is_required(name: str) -> None:
    with pytest.raises(ValidationError):
        IncomingEvent.model_validate({k: v for k, v in E06.items() if k != name})


def test_a_new_event_is_saved(conn: psycopg.Connection) -> None:
    accepted = accept(conn, event())
    assert accepted.admission == Admission.NEW
    stored = accepted.event
    assert stored is not None
    assert (stored.tenant, stored.phone, stored.seq) == ("bytekart", E06["from"], 1)
    assert (stored.body, stored.state, stored.reply) == (E06["text"], "received", None)
    assert stored.sent_at == event().sent_at


def test_again_while_it_is_running(conn: psycopg.Connection) -> None:
    first = accept(conn, event())
    assert accept(conn, event()) == Accepted(Admission.RUNNING, first.event)
    assert count_events(conn) == 1


@pytest.mark.parametrize("state", ["done", "waiting"])
def test_again_after_it_has_a_reply(conn: psycopg.Connection, state: str) -> None:
    accept(conn, event())
    conn.execute(
        "update events set state = %s, reply = 'hello', actions = '[]'", [state]
    )
    again = accept(conn, event())
    assert again.admission == Admission.ANSWERED
    assert again.event is not None
    assert (again.event.reply, again.event.state) == ("hello", state)


@pytest.mark.parametrize(
    "changes", [{"text": "something else"}, {"from": "+8801711000002"}]
)
def test_the_same_id_with_other_content_shows_nothing(
    conn: psycopg.Connection, changes: dict[str, str]
) -> None:
    accept(conn, event())
    conn.execute("update events set state = 'done', reply = 'private'")
    assert accept(conn, event(**changes)) == Accepted(Admission.CONFLICT, None)
    assert count_events(conn) == 1


def test_the_same_id_of_another_brand_is_another_event(
    conn: psycopg.Connection,
) -> None:
    accept(conn, event())
    assert accept(conn, event(tenant="aurora")).admission == Admission.NEW


def test_twice_at_the_same_moment(pool: ConnectionPool) -> None:
    """The second insert waits until the first transaction has ended."""
    second: list[Accepted] = []

    def send_again() -> None:
        with pool.connection() as conn:
            second.append(accept(conn, event()))

    thread = threading.Thread(target=send_again)
    with pool.connection() as conn:
        assert accept(conn, event()).admission == Admission.NEW
        thread.start()
        thread.join(timeout=0.3)
        assert thread.is_alive()  # not committed yet, so the other one has to wait
    thread.join(timeout=10)

    assert [accepted.admission for accepted in second] == [Admission.RUNNING]
    with pool.connection() as conn:
        assert count_events(conn) == 1


def test_a_printed_event_shows_no_personal_data(conn: psycopg.Connection) -> None:
    printed = repr(accept(conn, event()).event)
    assert "e06" in printed
    assert "01711000001" not in printed and "status ki" not in printed
