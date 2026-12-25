"""The five tools: the only place where the agent can change data.

`execute` is the one way in, so no tool can skip the common part:

1. Lock the customer's row and check that this run still holds the lease.
2. Return the saved result if this step has one.
3. Check the arguments.
4. Do the work, by the rules in policies/rules.py.
5. Save the change, the result, the audit row and any handover in one transaction.

No tool accepts a brand, a phone or an amount. No tool approves or pays.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from support_agent import audit
from support_agent.agent.order_choice import is_named
from support_agent.agent.runs import LeaseLost, RunContext, still_holds
from support_agent.db.pool import limit_to_brand
from support_agent.messages.handovers import hand_over
from support_agent.messages.intake import recent_texts
from support_agent.orders.cleaning import Order
from support_agent.orders.store import (
    find_order,
    find_orders,
    mark_cancelled,
    set_address,
)
from support_agent.policies.rules import (
    PREPAID,
    Verdict,
    is_automatic_refund,
    may_cancel,
    may_change_address,
)
from support_agent.refunds.states import Refund, State, create_refund, get_refund

# "Cancel it" can arrive after "don't cancel". Checked last, just before a change: a
# refusal changes nothing, so it needs no person
LATE = "a later message was already answered"


@dataclass(frozen=True)
class Outcome:
    result: dict[str, Any]  # what the model sees, and what the reply is built from
    handover: str | None = None  # why a person must look. Opens a ticket


# What the model may send. Anything else is an error, also an extra `amount`.
# The model reads the docstrings and descriptions here. They are part of the prompt, so
# a change needs a new PROMPT_VERSION in models.py


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


OrderId = Annotated[
    str,
    BeforeValidator(_upper),
    StringConstraints(pattern=r"^ORD-[0-9]{1,10}$"),
    Field(description="ORD- and a number, from the customer or from find_my_orders"),
]
Text = StringConstraints(strip_whitespace=True, min_length=1, max_length=300)


class FindMyOrders(Arguments):
    """Get the orders of this customer, with their status and refund."""


class CancelOrder(Arguments):
    """Cancel one order. Only when the customer clearly asks to cancel."""

    order_id: OrderId


class ChangeAddress(Arguments):
    """Change the delivery address of one order. Only with a new address from the
    customer."""

    order_id: OrderId
    new_address: Annotated[
        str, Text, Field(description="Copied as the customer wrote it")
    ]


class RequestRefund(Arguments):
    """Ask our team for a refund or a return of one order. It pays nothing."""

    order_id: OrderId
    reason: Annotated[
        Literal["damaged", "changed_mind", "not_received", "other"],
        Field(description="damaged: the item arrived broken, torn or spoiled"),
    ]


class HandoverToHuman(Arguments):
    """Pass the conversation to a person of our team. When the customer asks for one, or
    when the tools and the policy cannot help."""

    reason: Annotated[str, Text, Field(description="For our team, in English")]


def execute(
    pool: ConnectionPool, ctx: RunContext, step: int, name: str, arguments: Any
) -> dict[str, Any]:
    """Run one tool call, once. The same step again returns the saved result."""
    with pool.connection() as conn:
        if not still_holds(conn, ctx):
            raise LeaseLost(ctx)
        limit_to_brand(conn, ctx.tenant)
        saved = conn.execute(
            "select result from tool_results where run_event = %s and step = %s",
            [ctx.run_event, step],
        ).fetchone()
        if saved is not None:
            return saved[0]

        outcome = _run(conn, ctx, name, arguments)

        conn.execute(
            "insert into tool_results (run_event, step, tool, arguments, result)"
            " values (%s, %s, %s, %s, %s)",
            [ctx.run_event, step, name, Jsonb(arguments), Jsonb(outcome.result)],
        )
        audit.record(
            conn,
            tenant=ctx.tenant,
            event=ctx.run_event,
            actor_type="code",
            actor=name,
            decision=outcome.result["result"],
            inputs={"step": step, "arguments": arguments, "result": outcome.result},
            policy_version=ctx.policy.version,
        )
        if outcome.handover is not None:
            hand_over(
                conn,
                tenant=ctx.tenant,
                event=ctx.run_event,
                order_id=outcome.result.get("order_id"),
                reason=outcome.handover,
            )
        return outcome.result


def _run(
    conn: psycopg.Connection, ctx: RunContext, name: str, arguments: Any
) -> Outcome:
    checked = check_call(name, arguments)
    if isinstance(checked, Outcome):
        return checked
    _, tool = TOOLS[name]
    return tool(conn, ctx, checked)


def check_call(name: str, arguments: Any) -> Arguments | Outcome:
    """The checked arguments, or what the model is told so that it can correct them."""
    if name not in TOOLS:
        return _invalid(f"there is no tool {name!r}, use one of: {', '.join(TOOLS)}")
    shape, _ = TOOLS[name]
    try:
        return shape.model_validate(arguments)
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}"
            for problem in error.errors()
        ]
        return _invalid("; ".join(problems))


def find_my_orders(
    conn: psycopg.Connection, ctx: RunContext, _: FindMyOrders
) -> Outcome:
    orders = find_orders(conn, ctx.customer)
    return Outcome(
        {"result": "orders", "orders": [order_facts(conn, order) for order in orders]}
    )


def cancel_order(
    conn: psycopg.Connection, ctx: RunContext, arguments: CancelOrder
) -> Outcome:
    order = _chosen_order(conn, ctx, arguments.order_id)
    if isinstance(order, Outcome):
        return order
    if order.status == "cancelled" and not order.holds:
        return _already_cancelled(conn, order)

    match may_cancel(order, ctx.policy):
        case Verdict.NEEDS_HUMAN:
            return _needs_human(order, _why_no_rule(order))
        case Verdict.REFUSED:
            return _refused(order, "too_late")
    if ctx.is_late:
        return _needs_human(order, LATE)

    mark_cancelled(conn, ctx.customer, order.order_id)
    result = _about(order, "cancelled")
    if order.payment not in PREPAID:
        return Outcome(result)  # nothing was paid, so there is nothing to refund
    refund = create_refund(
        conn,
        order,
        reason="cancelled",
        event=ctx.run_event,
        policy_version=ctx.policy.version,
        automatic=is_automatic_refund(order),
        photo_required=False,
    )
    result["refund"] = _refund_facts(refund)
    if refund.state == State.REJECTED:
        # Rejected before the order was cancelled. Now the money is owed after all
        return Outcome(result, "cancelled now, but its refund was rejected before")
    return Outcome(result)


def change_address(
    conn: psycopg.Connection, ctx: RunContext, arguments: ChangeAddress
) -> Outcome:
    order = _chosen_order(conn, ctx, arguments.order_id)
    if isinstance(order, Outcome):
        return order

    match may_change_address(order, ctx.policy):
        case Verdict.NEEDS_HUMAN:
            return _needs_human(order, _why_no_rule(order))
        case Verdict.REFUSED:
            return _refused(order, "too_late")
    if ctx.is_late:
        return _needs_human(order, LATE)

    set_address(conn, ctx.customer, order.order_id, arguments.new_address)
    return Outcome(_about(order, "changed") | {"new_address": arguments.new_address})


def request_refund(
    conn: psycopg.Connection, ctx: RunContext, arguments: RequestRefund
) -> Outcome:
    """Never leads to a payment without a person: `automatic` is always False. So a late
    message may ask for it too: the approvals page shows what the customer wrote since."""
    order = _chosen_order(conn, ctx, arguments.order_id)
    if isinstance(order, Outcome):
        return order
    refund = get_refund(conn, order)
    if refund is None:
        if order.payment == "COD" and order.status in {
            *("placed", "packed", "shipped", "cancelled"),
        }:
            return _refused(order, "nothing_paid")
        if order.total_bdt is None or order.payment is None or order.status is None:
            return _needs_human(order, "the amount or the payment is not known")
        refund = create_refund(
            conn,
            order,
            reason=arguments.reason,
            event=ctx.run_event,
            policy_version=ctx.policy.version,
            automatic=False,
            photo_required=arguments.reason == "damaged",
        )
    return Outcome(_about(order, refund.state) | {"refund": _refund_facts(refund)})


def handover_to_human(
    conn: psycopg.Connection, ctx: RunContext, arguments: HandoverToHuman
) -> Outcome:
    return Outcome({"result": "handed_over"}, arguments.reason)


TOOLS: dict[str, tuple[type[Arguments], Callable[..., Outcome]]] = {
    "find_my_orders": (FindMyOrders, find_my_orders),
    "cancel_order": (CancelOrder, cancel_order),
    "change_address": (ChangeAddress, change_address),
    "request_refund": (RequestRefund, request_refund),
    "handover_to_human": (HandoverToHuman, handover_to_human),
}


def order_facts(conn: psycopg.Connection, order: Order) -> dict[str, Any]:
    """What the customer and the model may know about an order. Plain values, because
    it is saved as JSON."""
    refund = get_refund(conn, order)
    return {
        "order_id": order.order_id,
        "item": order.item,
        "qty": order.qty,
        "total_bdt": order.total_bdt,
        "order_date": order.order_date.isoformat() if order.order_date else None,
        "status": order.status,
        "payment": order.payment,
        "refund": _refund_facts(refund) if refund else None,
    }


def _chosen_order(
    conn: psycopg.Connection, ctx: RunContext, order_id: str
) -> Order | Outcome:
    """The order an action is about, locked. Or the reason why there is no action."""
    order = find_order(conn, ctx.customer, order_id, lock=True)
    if order is None:
        # The same answer for "does not exist" and for "belongs to somebody else"
        return Outcome({"result": "not_found", "order_id": order_id})
    orders = find_orders(conn, ctx.customer)
    if not is_named(order, orders, recent_texts(conn, ctx.run_event)):
        choices = [order_facts(conn, one) for one in orders]
        return Outcome({"result": "ask_which", "orders": choices})
    if ctx.has_gap:
        return Outcome(_about(order, "waiting"))
    return order


def _already_cancelled(conn: psycopg.Connection, order: Order) -> Outcome:
    refund = get_refund(conn, order)
    if refund is None and order.payment in PREPAID:
        # Cancelled in the client's old system, which may have refunded it already
        return _needs_human(order, "cancelled before, and its refund is not known")
    facts = {"refund": _refund_facts(refund)} if refund else {}
    return Outcome(_about(order, "already_cancelled") | facts)


def _why_no_rule(order: Order) -> str:
    if order.holds:
        return f"the order is on hold: {', '.join(sorted(order.holds))}"
    return "the policy has no rule for this case"


def _about(order: Order, result: str) -> dict[str, Any]:
    """`status` is the one from before the action."""
    return {
        "result": result,
        "order_id": order.order_id,
        "item": order.item,
        "status": order.status,
    }


def _refused(order: Order, why: str) -> Outcome:
    return Outcome(_about(order, "refused") | {"why": why})


def _needs_human(order: Order, why: str) -> Outcome:
    return Outcome(_about(order, "needs_human") | {"why": why}, why)


def _invalid(problem: str) -> Outcome:
    return Outcome({"result": "invalid", "problem": problem})


def _refund_facts(refund: Refund) -> dict[str, Any]:
    return {
        "state": str(refund.state),
        "amount_bdt": refund.amount_bdt,
        "photo_required": refund.photo_required,
    }
