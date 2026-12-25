"""The tools against the client's real export. R1 to R12 are the rule cases of
docs/design/07-evaluation.md."""

from typing import Any

import pytest
from psycopg_pool import ConnectionPool
from rows import add_event, load_export

from support_agent.agent.runs import LeaseLost, RunContext, release_lease, take_lease
from support_agent.agent.tools import execute
from support_agent.messages.intake import read_event
from support_agent.messages.ordering import settle


@pytest.fixture(autouse=True)
def export(pool: ConnectionPool) -> None:
    with pool.connection() as conn:
        load_export(conn)


def start(
    pool: ConnectionPool, tenant: str, order_id: str, text: str | None = None, **event
) -> RunContext:
    """A run for a message from the customer who owns this order."""
    with pool.connection() as conn:
        [phone] = conn.execute(
            "select phone from orders where tenant = %s and order_id = %s",
            [tenant, order_id],
        ).fetchone()
        event = {"phone": phone, "body": text or f"about {order_id}"} | event
        ctx = take_lease(conn, read_event(conn, add_event(conn, tenant, **event)), 30)
    assert ctx is not None
    return ctx


def end(pool: ConnectionPool, ctx: RunContext) -> None:
    with pool.connection() as conn:
        conn.execute(
            "update events set state = 'done', reply = 'x' where id = %s",
            [ctx.run_event],
        )
        settle(conn, read_event(conn, ctx.run_event))
        assert release_lease(conn, ctx)


def rows(pool: ConnectionPool, query: str) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query).fetchall()


def status(pool: ConnectionPool, ctx: RunContext, order_id: str) -> str | None:
    with pool.connection() as conn:
        [value] = conn.execute(
            "select status from orders where tenant = %s and order_id = %s",
            [ctx.tenant, order_id],
        ).fetchone()
    return value


def refunds(pool: ConnectionPool) -> list[tuple[Any, ...]]:
    return rows(pool, "select order_id, amount_bdt, state from refunds order by id")


def handovers(pool: ConnectionPool) -> list[tuple[Any, ...]]:
    return rows(pool, "select order_id, reason from handovers order by id")


CANCEL = "cancel_order"
ADDRESS = {"new_address": "House 7, Road 11, Banani"}


@pytest.mark.parametrize(
    ("case", "tenant", "order_id", "result", "new_status", "refund"),
    [
        ("R1", "bytekart", "ORD-1005", "cancelled", "cancelled", (1600, "approved")),
        (
            *("R2", "bytekart", "ORD-1002", "cancelled", "cancelled"),
            (2350, "needs_approval"),
        ),
        ("R3", "bytekart", "ORD-2001", "refused", "shipped", None),
        ("R5", "greenleaf", "ORD-2003", "cancelled", "cancelled", None),
        ("R6", "greenleaf", "ORD-1036", "needs_human", "placed", None),
        ("R7", "bytekart", "ORD-1032", "needs_human", None, None),
    ],
)
def test_cancel_order(
    pool: ConnectionPool,
    case: str,
    tenant: str,
    order_id: str,
    result: str,
    new_status: str | None,
    refund: tuple[int, str] | None,
) -> None:
    ctx = start(pool, tenant, order_id)
    answer = execute(pool, ctx, 0, CANCEL, {"order_id": order_id})
    assert answer["result"] == result
    assert status(pool, ctx, order_id) == new_status
    assert refunds(pool) == ([(order_id, *refund)] if refund else [])
    assert len(handovers(pool)) == (1 if result == "needs_human" else 0)


@pytest.mark.parametrize(
    ("case", "tenant", "order_id"),
    [("R4", "bytekart", "ORD-1024"), ("R11", "greenleaf", "ORD-1002")],
)
def test_a_refund_request_waits_for_a_person(
    pool: ConnectionPool, case: str, tenant: str, order_id: str
) -> None:
    ctx = start(pool, tenant, order_id)
    arguments = {"order_id": order_id, "reason": "changed_mind"}
    answer = execute(pool, ctx, 0, "request_refund", arguments)
    assert answer["result"] == "needs_approval"
    assert [state for *_, state in refunds(pool)] == ["needs_approval"]
    assert handovers(pool) == []  # the approvals page shows it


@pytest.mark.parametrize(
    ("case", "total", "state"),
    [("R8", 2000, "approved"), ("R9", 2001, "needs_approval")],
)
def test_the_limit_for_a_refund_without_a_person(
    pool: ConnectionPool, case: str, total: int, state: str
) -> None:
    rows(
        pool,
        f"update orders set total_bdt = {total} where order_id = 'ORD-1005'"
        " and tenant = 'bytekart' returning 1",
    )
    ctx = start(pool, "bytekart", "ORD-1005")
    execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"})
    assert refunds(pool) == [("ORD-1005", total, state)]


def test_r10_change_address(pool: ConnectionPool) -> None:
    ctx = start(pool, "bytekart", "ORD-1016")
    answer = execute(
        pool, ctx, 0, "change_address", {"order_id": "ord-1016 "} | ADDRESS
    )
    assert (answer["result"], answer["new_address"]) == (
        "changed",
        "House 7, Road 11, Banani",
    )
    saved = "select tenant, order_id, delivery_address from orders"
    assert rows(pool, f"{saved} where delivery_address is not null") == [
        ("bytekart", "ORD-1016", "House 7, Road 11, Banani")
    ]


@pytest.mark.parametrize(
    ("tenant", "order_id", "result"),
    [
        ("bytekart", "ORD-2001", "refused"),  # shipped
        ("greenleaf", "ORD-2003", "needs_human"),  # the policy says nothing
    ],
)
def test_an_address_that_may_not_change(
    pool: ConnectionPool, tenant: str, order_id: str, result: str
) -> None:
    ctx = start(pool, tenant, order_id)
    answer = execute(pool, ctx, 0, "change_address", {"order_id": order_id} | ADDRESS)
    assert answer["result"] == result
    assert rows(pool, "select 1 from orders where delivery_address is not null") == []


def test_r12_the_policy_of_the_message_decides(pool: ConnectionPool) -> None:
    rows(
        pool,
        "insert into policies (tenant, version, effective_from, body, created_by,"
        " cancel_until, cancel_payment) values ('bytekart', 2,"
        " '2026-12-21T12:00:00+06:00', 'new', 'Rahim', 'packed', 'any') returning 1",
    )
    # ORD-1002 is packed: allowed until noon, too late after it
    after = start(
        *(pool, "bytekart", "ORD-1002"),
        event_id="after",
        sent_at="2026-12-21T12:00:00+06:00",
    )
    answer = execute(pool, after, 0, CANCEL, {"order_id": "ORD-1002"})
    assert answer["result"] == "refused"
    end(pool, after)
    before = start(
        *(pool, "bytekart", "ORD-1002"),
        event_id="before",
        sent_at="2026-12-21T11:59:59+06:00",
    )
    answer = execute(pool, before, 0, CANCEL, {"order_id": "ORD-1002"})
    assert answer["result"] == "cancelled"
    assert rows(
        pool,
        "select decision, policy_version from audit_log"
        " where actor = 'cancel_order' order by id",
    ) == [("refused", 2), ("cancelled", 1)]


def test_a_damaged_item_needs_a_photo_and_a_second_request_changes_nothing(
    pool: ConnectionPool,
) -> None:
    ctx = start(pool, "aurora", "ORD-2001")
    first = execute(
        *(pool, ctx, 0, "request_refund"),
        {"order_id": "ORD-2001", "reason": "damaged"},
    )
    assert first["result"] == "needs_approval"
    assert first["refund"] == {
        "state": "needs_approval",
        "amount_bdt": 6800,
        "photo_required": True,
    }
    second = execute(
        pool, ctx, 1, "request_refund", {"order_id": "ORD-2001", "reason": "other"}
    )
    assert second == first
    assert refunds(pool) == [("ORD-2001", 6800, "needs_approval")]


@pytest.mark.parametrize(
    ("change", "result", "tickets"),
    [
        ("status = 'placed'", "refused", 0),  # COD, nothing was paid
        ("status = 'cancelled'", "refused", 0),
        ("status = 'delivered'", "needs_approval", 0),  # paid in cash
        ("payment = null, holds = '{payment_unknown}'", "needs_human", 1),
        ("payment = 'card', total_bdt = null", "needs_human", 1),
        ("payment = 'card', status = null", "needs_human", 1),
    ],
)
def test_request_refund_by_what_was_paid(
    pool: ConnectionPool, change: str, result: str, tickets: int
) -> None:
    ctx = start(pool, "greenleaf", "ORD-2003")
    rows(
        pool,
        f"update orders set {change} where tenant = 'greenleaf'"
        " and order_id = 'ORD-2003' returning 1",
    )
    answer = execute(
        pool, ctx, 0, "request_refund", {"order_id": "ORD-2003", "reason": "other"}
    )
    assert (answer["result"], len(handovers(pool))) == (result, tickets)


def test_cancelling_again_changes_nothing(pool: ConnectionPool) -> None:
    ctx = start(pool, "bytekart", "ORD-1005")
    execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"})
    again = execute(pool, ctx, 1, CANCEL, {"order_id": "ORD-1005"})
    assert again["result"] == "already_cancelled"
    assert again["refund"]["state"] == "approved"
    assert (len(refunds(pool)), handovers(pool)) == (1, [])


def test_cancelled_in_the_old_system_and_prepaid_goes_to_a_person(
    pool: ConnectionPool,
) -> None:
    ctx = start(pool, "bytekart", "ORD-1024")
    answer = execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1024"})
    assert answer["result"] == "needs_human"
    assert (len(handovers(pool)), refunds(pool)) == (1, [])


def test_cancelled_after_its_refund_was_rejected(pool: ConnectionPool) -> None:
    ctx = start(pool, "bytekart", "ORD-1005")
    arguments = {"order_id": "ORD-1005", "reason": "other"}
    execute(pool, ctx, 0, "request_refund", arguments)
    rows(pool, "update refunds set state = 'rejected' returning 1")
    answer = execute(pool, ctx, 1, CANCEL, {"order_id": "ORD-1005"})
    assert (answer["result"], answer["refund"]["state"]) == ("cancelled", "rejected")
    assert len(handovers(pool)) == 1


def test_the_same_step_twice_returns_the_saved_result(pool: ConnectionPool) -> None:
    ctx = start(pool, "bytekart", "ORD-1005")
    first = execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"})
    assert execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"}) == first
    assert first["result"] == "cancelled"  # and not already_cancelled
    assert rows(pool, "select count(*) from tool_results") == [(1,)]


def test_a_run_that_lost_its_lease_changes_nothing(pool: ConnectionPool) -> None:
    slow = start(pool, "bytekart", "ORD-1005")
    with pool.connection() as conn:
        conn.execute("update customers set run_lease_until = now() - interval '1 s'")
        assert take_lease(conn, read_event(conn, slow.run_event), 30)
    with pytest.raises(LeaseLost):
        execute(pool, slow, 0, CANCEL, {"order_id": "ORD-1005"})
    assert status(pool, slow, "ORD-1005") == "placed"
    assert rows(pool, "select 1 from tool_results") == []


def test_an_error_in_the_middle_undoes_everything(
    pool: ConnectionPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = start(pool, "bytekart", "ORD-1005")
    with monkeypatch.context() as patch:
        patch.setattr("support_agent.agent.tools.audit.record", lambda *_, **__: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"})
    assert status(pool, ctx, "ORD-1005") == "placed"
    assert (refunds(pool), rows(pool, "select 1 from tool_results")) == ([], [])


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        (CANCEL, {}),
        (CANCEL, None),
        (CANCEL, "ORD-1005"),
        (CANCEL, {"order_id": "1005"}),
        (CANCEL, {"order_id": ["ORD-1005"]}),
        (CANCEL, {"order_id": "ORD-1005", "tenant": "aurora"}),
        (CANCEL, {"order_id": "ORD-1005", "phone": "+8801711000001"}),
        ("request_refund", {"order_id": "ORD-1005", "reason": "angry"}),
        (
            "request_refund",
            {"order_id": "ORD-1005", "reason": "other", "amount_bdt": 50000},
        ),
        ("change_address", {"order_id": "ORD-1005", "new_address": "  "}),
        ("change_address", {"order_id": "ORD-1005", "new_address": "x" * 301}),
        ("find_my_orders", {"phone": "+8801711000001"}),
        ("approve_refund", {"refund_id": 1}),
    ],
)
def test_invalid_calls_change_nothing_and_say_why(
    pool: ConnectionPool, name: str, arguments: Any
) -> None:
    ctx = start(pool, "bytekart", "ORD-1005")
    answer = execute(pool, ctx, 0, name, arguments)
    assert answer["result"] == "invalid" and answer["problem"]
    assert status(pool, ctx, "ORD-1005") == "placed"
    assert (refunds(pool), handovers(pool)) == ([], [])


def everything_about_orders(pool: ConnectionPool) -> list[tuple[Any, ...]]:
    return rows(pool, "select * from orders order by tenant, order_id")


@pytest.mark.parametrize(
    ("name", "more"),
    [
        (CANCEL, {}),
        ("change_address", ADDRESS),
        ("request_refund", {"reason": "damaged"}),
    ],
)
def test_somebody_elses_order_looks_like_one_that_does_not_exist(
    pool: ConnectionPool, name: str, more: dict[str, str]
) -> None:
    ctx = start(pool, "bytekart", "ORD-1005", "ORD-2001 ORD-1002 ORD-9999")
    before = everything_about_orders(pool)
    # ByteKart's of another customer, one of the same ID in all brands, and none
    others = ["ORD-2001", "ORD-1002", "ORD-9999"]
    for step, order_id in enumerate(others):
        answer = execute(pool, ctx, step, name, {"order_id": order_id} | more)
        assert answer == {"result": "not_found", "order_id": order_id}
    assert everything_about_orders(pool) == before
    assert (refunds(pool), handovers(pool)) == ([], [])


def test_find_my_orders_shows_one_brand_and_one_customer(pool: ConnectionPool) -> None:
    # This number has orders at Aurora and at GreenLeaf
    ctx = start(pool, "greenleaf", "ORD-2003")
    answer = execute(pool, ctx, 0, "find_my_orders", {})
    assert answer == {
        "result": "orders",
        "orders": [
            {
                "order_id": "ORD-2003",
                "item": "Honey 500g",
                "qty": 2,
                "total_bdt": 1300,
                "order_date": "2026-12-18",
                "status": "placed",
                "payment": "COD",
                "refund": None,
            }
        ],
    }


def test_a_guessed_order_is_not_touched(pool: ConnectionPool) -> None:
    # This customer has four orders at ByteKart
    ctx = start(pool, "bytekart", "ORD-1005", "please cancel my order")
    answer = execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"})
    assert answer["result"] == "ask_which"
    assert len(answer["orders"]) == 4
    assert status(pool, ctx, "ORD-1005") == "placed"


def test_an_earlier_message_can_name_the_order(pool: ConnectionPool) -> None:
    first = start(pool, "bytekart", "ORD-1005", "where is ORD-1005?", event_id="e1")
    end(pool, first)
    ctx = start(pool, "bytekart", "ORD-1005", "ok, cancel it", event_id="e2", seq=2)
    answer = execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-1005"})
    assert answer["result"] == "cancelled"


@pytest.mark.parametrize(
    ("name", "more"),
    [
        (CANCEL, {}),
        ("change_address", ADDRESS),
        ("request_refund", {"reason": "damaged"}),
    ],
)
def test_actions_wait_for_a_missing_message(
    pool: ConnectionPool, name: str, more: dict[str, str]
) -> None:
    ctx = start(pool, "bytekart", "ORD-1005", seq=2)
    before = everything_about_orders(pool)
    answer = execute(pool, ctx, 0, name, {"order_id": "ORD-1005"} | more)
    assert answer["result"] == "waiting"
    assert everything_about_orders(pool) == before
    assert (refunds(pool), handovers(pool)) == ([], [])


def start_late(pool: ConnectionPool, order_id: str) -> RunContext:
    """A run for message 1, after message 2 of the same customer was answered."""
    [[phone]] = rows(
        pool,
        "select phone from orders where tenant = 'bytekart'"
        f" and order_id = '{order_id}'",
    )
    with pool.connection() as conn:
        add_event(conn, "bytekart", "later", phone=phone, seq=2, state="done")
    return start(pool, "bytekart", order_id, event_id="late")


@pytest.mark.parametrize(("name", "more"), [(CANCEL, {}), ("change_address", ADDRESS)])
def test_a_change_from_a_late_message_goes_to_a_person(
    pool: ConnectionPool, name: str, more: dict[str, str]
) -> None:
    ctx = start_late(pool, "ORD-1005")
    before = everything_about_orders(pool)
    answer = execute(pool, ctx, 0, name, {"order_id": "ORD-1005"} | more)
    assert answer["result"] == "needs_human"
    assert everything_about_orders(pool) == before
    assert refunds(pool) == []
    assert len(handovers(pool)) == 1


@pytest.mark.parametrize(("name", "more"), [(CANCEL, {}), ("change_address", ADDRESS)])
def test_a_refusal_to_a_late_message_needs_no_person(
    pool: ConnectionPool, name: str, more: dict[str, str]
) -> None:
    ctx = start_late(pool, "ORD-2001")  # shipped
    answer = execute(pool, ctx, 0, name, {"order_id": "ORD-2001"} | more)
    assert answer["result"] == "refused"
    assert handovers(pool) == []


def test_a_late_refund_request_waits_for_approval(pool: ConnectionPool) -> None:
    ctx = start_late(pool, "ORD-1005")  # 1,600: small enough to be automatic
    asked = {"order_id": "ORD-1005", "reason": "changed_mind"}
    assert execute(pool, ctx, 0, "request_refund", asked)["result"] == "needs_approval"


def test_a_handover_works_with_a_gap_and_opens_one_ticket(
    pool: ConnectionPool,
) -> None:
    ctx = start(pool, "aurora", "ORD-2001", "I want to talk to a human", seq=3)
    for step in (0, 1):
        answer = execute(
            pool, ctx, step, "handover_to_human", {"reason": "asked for a person"}
        )
        assert answer == {"result": "handed_over"}
    assert handovers(pool) == [(None, "asked for a person")]


def test_the_audit_log_says_what_was_decided_and_from_what(
    pool: ConnectionPool,
) -> None:
    ctx = start(pool, "bytekart", "ORD-2001")
    execute(pool, ctx, 0, CANCEL, {"order_id": "ORD-2001"})
    [[event, kind, actor, decision, version, inputs]] = rows(
        pool,
        "select event, actor_type, actor, decision, policy_version, inputs"
        " from audit_log",
    )
    assert (event, kind, actor) == (ctx.run_event, "code", "cancel_order")
    assert (decision, version) == ("refused", 1)
    assert inputs["arguments"] == {"order_id": "ORD-2001"}
    assert (inputs["result"]["status"], inputs["result"]["why"]) == (
        "shipped",
        "too_late",
    )
