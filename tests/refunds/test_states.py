from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg
import pytest
from psycopg_pool import ConnectionPool
from rows import add_event, add_order

from support_agent.orders.cleaning import Hold, Order
from support_agent.refunds import states
from support_agent.refunds.states import Decision, Refund, Result, State

AURORA = ["aurora"]


def create(
    conn: psycopg.Connection,
    order: Order,
    event: int,
    *,
    automatic: bool = False,
    photo_required: bool = False,
) -> Refund:
    return states.create_refund(
        conn,
        order,
        reason="cancelled",
        event=event,
        policy_version=1,
        automatic=automatic,
        photo_required=photo_required,
    )


def approve(
    conn: psycopg.Connection,
    refund: Refund,
    *,
    by: str = "Rahim",
    tenants: list[str] = AURORA,
    photo_confirmed: bool = False,
    seen_messages: int = 1,
) -> Decision:
    return states.approve(
        conn,
        refund.id,
        by=by,
        tenants=tenants,
        photo_confirmed=photo_confirmed,
        seen_messages=seen_messages,
    )


def set_state(conn: psycopg.Connection, refund: Refund, state: State) -> None:
    conn.execute(
        "update refunds set state = %s, attempts = 8 where id = %s", [state, refund.id]
    )


def audit_rows(conn: psycopg.Connection) -> list[tuple[str, str, str]]:
    return conn.execute(
        "select actor_type, actor, decision from audit_log order by id"
    ).fetchall()


@pytest.fixture
def waiting(conn: psycopg.Connection) -> Refund:
    return create(conn, add_order(conn, 6800), add_event(conn))


# Creating


@pytest.mark.parametrize(
    ("total", "state"), [(2000, State.APPROVED), (2001, State.NEEDS_APPROVAL)]
)
def test_the_limit_for_an_automatic_refund(
    conn: psycopg.Connection, total: int, state: State
) -> None:
    refund = create(conn, add_order(conn, total), add_event(conn), automatic=True)
    assert (refund.state, refund.amount_bdt) == (state, total)
    assert audit_rows(conn) == [("code", "create_refund", f"refund_{state}")]


def test_nothing_is_automatic_unless_asked(conn: psycopg.Connection) -> None:
    refund = create(conn, add_order(conn, 100), add_event(conn), automatic=False)
    assert refund.state == State.NEEDS_APPROVAL


def test_a_held_order_is_never_automatic(conn: psycopg.Connection) -> None:
    order = add_order(conn, 100, holds=frozenset({Hold.POSSIBLE_DOUBLE_ORDER}))
    refund = create(conn, order, add_event(conn), automatic=True)
    assert refund.state == State.NEEDS_APPROVAL


def test_a_refund_that_needs_a_photo_is_never_automatic(
    conn: psycopg.Connection,
) -> None:
    order, event = add_order(conn, 100), add_event(conn)
    refund = create(conn, order, event, automatic=True, photo_required=True)
    assert refund.state == State.NEEDS_APPROVAL


def test_an_order_without_a_valid_total_cannot_be_refunded(
    conn: psycopg.Connection,
) -> None:
    order, event = add_order(conn, None), add_event(conn)
    with pytest.raises(ValueError, match="no valid total"):
        create(conn, order, event, automatic=True)
    assert audit_rows(conn) == []


def test_asking_again_returns_the_same_refund(conn: psycopg.Connection) -> None:
    order = add_order(conn, 1500)
    first = create(conn, order, add_event(conn, event_id="e01"))
    second = create(conn, order, add_event(conn, event_id="e02"), automatic=True)
    assert second == first
    assert len(audit_rows(conn)) == 1


def test_two_messages_ask_at_the_same_moment(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        order = add_order(conn)
        events = [add_event(conn, event_id=event_id) for event_id in ("e01", "e02")]
    start_together = Barrier(2)

    def ask(event: int) -> Refund:
        with pool.connection() as conn:
            start_together.wait()
            return create(conn, order, event)

    with ThreadPoolExecutor(2) as threads:
        first, second = threads.map(ask, events, timeout=20)
    assert first == second
    with pool.connection() as conn:
        assert len(audit_rows(conn)) == 1


# Approving


def test_approving(conn: psycopg.Connection, waiting: Refund) -> None:
    decision = approve(conn, waiting)
    refund = decision.refund
    assert decision.result == Result.DONE
    assert refund is not None
    assert (refund.state, refund.decided_by) == (State.APPROVED, "Rahim")
    assert refund.decided_at is not None
    assert audit_rows(conn)[-1] == ("approver", "Rahim", "refund_approved")
    due = conn.execute("select next_try_at <= now() from refunds").fetchone()
    assert due == (True,)


def test_two_approvers_at_the_same_moment(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        waiting = create(conn, add_order(conn, 6800), add_event(conn))
    start_together = Barrier(2)

    def click(name: str) -> Decision:
        with pool.connection() as conn:
            start_together.wait()
            return approve(conn, waiting, by=name)

    with ThreadPoolExecutor(2) as threads:
        decisions = dict(
            zip(
                ("Rahim", "Karim"),
                threads.map(click, ("Rahim", "Karim"), timeout=20),
                strict=True,
            )
        )

    [winner] = [n for n, d in decisions.items() if d.result == Result.DONE]
    [loser] = [n for n in decisions if n != winner]
    assert decisions[loser].result == Result.WRONG_STATE
    seen = decisions[loser].refund
    assert seen is not None
    assert (seen.state, seen.decided_by) == (State.APPROVED, winner)
    assert seen.decided_at is not None
    with pool.connection() as conn:
        assert audit_rows(conn)[1:] == [("approver", winner, "refund_approved")]


def test_a_damaged_item_needs_a_seen_photo(conn: psycopg.Connection) -> None:
    refund = create(conn, add_order(conn), add_event(conn), photo_required=True)

    refused = approve(conn, refund, photo_confirmed=False)
    assert refused == Decision(Result.PHOTO_REQUIRED, refund)
    assert len(audit_rows(conn)) == 1

    approved = approve(conn, refund, photo_confirmed=True)
    assert approved.result == Result.DONE
    assert approved.refund is not None
    assert approved.refund.photo_confirmed_by == "Rahim"


def test_no_photo_is_recorded_when_none_was_needed(
    conn: psycopg.Connection, waiting: Refund
) -> None:
    refund = approve(conn, waiting, photo_confirmed=True).refund
    assert refund is not None
    assert refund.photo_confirmed_by is None


def test_a_message_that_nobody_has_seen_stops_the_approval(
    conn: psycopg.Connection, waiting: Refund
) -> None:
    # The same phone writes to another brand, and somebody else to this one
    add_event(conn, "bytekart", "e02")
    add_event(conn, event_id="e03", phone="+8801711000002")
    add_event(conn, event_id="e04", seq=2, body="no refund, I will keep it")

    for wrong in (0, 1, 3, 2**31 - 1):
        refused = approve(conn, waiting, seen_messages=wrong)
        assert refused == Decision(Result.NEW_MESSAGE, waiting)
    assert len(audit_rows(conn)) == 1

    assert approve(conn, waiting, seen_messages=2).result == Result.DONE
    seen = "select (inputs ->> 'seen_messages')::int from audit_log order by id desc"
    assert conn.execute(seen).fetchone() == (2,)


def test_a_message_with_a_lower_id_that_appears_later(pool: ConnectionPool) -> None:
    """Postgres gives out the ID before the transaction ends. A page that remembered the
    last ID would miss this message."""
    with pool.connection() as conn:
        waiting = create(conn, add_order(conn, 6800), add_event(conn))
    with pool.connection() as slow:
        lower = add_event(slow, event_id="slow", seq=2, body="no refund, please")
        with pool.connection() as conn:
            higher = add_event(conn, event_id="fast", seq=3)
        with pool.connection() as conn:
            [(on_the_page, last)] = conn.execute("select count(*), max(id) from events")
    assert (on_the_page, last) == (2, higher)
    assert lower < higher
    with pool.connection() as conn:
        decision = approve(conn, waiting, seen_messages=on_the_page)
    assert decision.result == Result.NEW_MESSAGE


def test_a_new_message_counts_before_a_missing_photo(conn: psycopg.Connection) -> None:
    refund = create(conn, add_order(conn), add_event(conn), photo_required=True)
    add_event(conn, event_id="e02", seq=2)
    for photo in (True, False):
        refused = approve(conn, refund, photo_confirmed=photo)
        assert refused == Decision(Result.NEW_MESSAGE, refund)


# Every change, seen as a table


def act(
    conn: psycopg.Connection, action: str, refund_id: int, tenants: list[str]
) -> Decision:
    match action:
        case "approve":
            return states.approve(
                conn,
                refund_id,
                by="Rahim",
                tenants=tenants,
                photo_confirmed=True,
                seen_messages=1,
            )
        case "reject":
            return states.reject(
                conn, refund_id, by="Rahim", tenants=tenants, reason="used item"
            )
        case "reopen":
            return states.reopen(conn, refund_id, by="Rahim", tenants=tenants)
        case "recheck":
            return states.recheck(conn, refund_id, by="Rahim", tenants=tenants)
        case "settle":
            return states.settle(
                conn, refund_id, by="Rahim", tenants=tenants, note="paid by bank"
            )
    raise AssertionError(action)


ALLOWED = {
    ("approve", State.NEEDS_APPROVAL): State.APPROVED,
    ("reject", State.NEEDS_APPROVAL): State.REJECTED,
    ("reopen", State.REJECTED): State.NEEDS_APPROVAL,
    ("recheck", State.UNRESOLVED): State.SENDING,
    ("settle", State.UNRESOLVED): State.SETTLED,
}
ACTIONS = ["approve", "reject", "reopen", "recheck", "settle"]


@pytest.mark.parametrize("before", State)
@pytest.mark.parametrize("action", ACTIONS)
def test_which_change_is_allowed_from_which_state(
    conn: psycopg.Connection, waiting: Refund, action: str, before: State
) -> None:
    set_state(conn, waiting, before)
    decision = act(conn, action, waiting.id, AURORA)

    after = ALLOWED.get((action, before))
    assert decision.result == (Result.DONE if after else Result.WRONG_STATE)
    assert decision.refund is not None
    assert decision.refund.state == (after or before)
    assert len(audit_rows(conn)) == (2 if after else 1)


@pytest.mark.parametrize("action", ACTIONS)
def test_another_brands_refund_looks_like_a_missing_one(
    conn: psycopg.Connection, waiting: Refund, action: str
) -> None:
    [before] = [state for name, state in ALLOWED if name == action]
    set_state(conn, waiting, before)

    not_theirs = act(conn, action, waiting.id, ["bytekart", "greenleaf"])
    missing = act(conn, action, 999, AURORA)
    assert not_theirs == missing == Decision(Result.NOT_FOUND, None)
    assert conn.execute("select state from refunds").fetchone() == (before,)
    assert len(audit_rows(conn)) == 1


def test_a_rejected_refund_is_reopened_not_created_again(
    conn: psycopg.Connection, waiting: Refund
) -> None:
    act(conn, "reject", waiting.id, AURORA)
    order = Order("aurora", "ORD-1", "+8801711000001", "x", 1, 6800, None, None, None)
    again = create(conn, order, add_event(conn, event_id="e02"), automatic=True)
    assert (again.id, again.state) == (waiting.id, State.REJECTED)

    reopened = act(conn, "reopen", waiting.id, AURORA).refund
    assert reopened == waiting  # nothing left of the old decision
    reason = conn.execute(
        "select inputs ->> 'reason' from audit_log where decision = 'refund_rejected'"
    ).fetchone()
    assert reason == ("used item",)


def test_a_recheck_starts_the_attempts_again(
    conn: psycopg.Connection, waiting: Refund
) -> None:
    set_state(conn, waiting, State.UNRESOLVED)
    refund = act(conn, "recheck", waiting.id, AURORA).refund
    assert refund is not None
    assert refund.attempts == 0
    due = conn.execute(
        "select next_try_at <= now() and lease_until is null from refunds"
    ).fetchone()
    assert due == (True,)


def test_settling_needs_a_note(conn: psycopg.Connection, waiting: Refund) -> None:
    set_state(conn, waiting, State.UNRESOLVED)
    for note in ("", "  \n"):
        refused = states.settle(conn, waiting.id, by="Karim", tenants=AURORA, note=note)
        assert refused.result == Result.NOTE_REQUIRED
        assert refused.refund is not None
        assert refused.refund.state == State.UNRESOLVED
    assert len(audit_rows(conn)) == 1


def test_rejecting_needs_a_reason(conn: psycopg.Connection, waiting: Refund) -> None:
    refused = states.reject(conn, waiting.id, by="Karim", tenants=AURORA, reason=" ")
    assert refused.result == Result.NOTE_REQUIRED
    assert refused.refund == waiting


def test_a_settled_refund_is_final(conn: psycopg.Connection, waiting: Refund) -> None:
    approve(conn, waiting, by="Karim")
    set_state(conn, waiting, State.UNRESOLVED)
    settled = act(conn, "settle", waiting.id, AURORA).refund
    assert settled is not None
    assert (settled.state, settled.decided_by) == (State.SETTLED, "Rahim")
    # Karim's approval stays in the history, and the note is there too
    assert [actor for _, actor, _ in audit_rows(conn)[1:]] == ["Karim", "Rahim"]
    note = "select inputs ->> 'note' from audit_log where decision = 'refund_settled'"
    assert conn.execute(note).fetchone() == ("paid by bank",)

    # The customer asks again, and nothing starts anew
    order = Order("aurora", "ORD-1", "+8801711000001", "x", 1, 6800, None, None, None)
    again = create(conn, order, add_event(conn, event_id="e02"), automatic=True)
    assert again == settled


def test_a_change_and_its_audit_row_are_one(
    conn: psycopg.Connection, waiting: Refund, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("no audit")

    monkeypatch.setattr(states.audit, "record", broken)
    with pytest.raises(RuntimeError, match="no audit"):
        approve(conn, waiting)
    assert conn.execute("select state from refunds").fetchone() == ("needs_approval",)
