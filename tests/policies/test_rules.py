"""Every combination that matters, for the settings each brand starts with."""

from datetime import UTC, datetime

import pytest

from support_agent.orders.cleaning import Hold, Order
from support_agent.policies.rules import (
    Policy,
    is_automatic_refund,
    may_cancel,
    may_change_address,
)


def policy(
    cancel_until: str | None, cancel_payment: str | None, address_until: str | None
) -> Policy:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return Policy("any", 1, start, "", cancel_until, cancel_payment, address_until)


AURORA = policy(None, None, None)
BYTEKART = policy("shipped", "any", "shipped")
GREENLEAF = policy("delivered", "COD", None)


def order(
    status: str | None = "placed",
    payment: str | None = "bKash",
    total_bdt: int | None = 1600,
    holds: frozenset[Hold] = frozenset(),
) -> Order:
    return Order(
        tenant="any",
        order_id="ORD-1",
        phone="+8801711000001",
        item="Power bank",
        qty=1,
        total_bdt=total_bdt,
        order_date=None,
        status=status,
        payment=payment,
        holds=holds,
    )


@pytest.mark.parametrize(
    ("settings", "payment", "placed", "packed", "shipped", "delivered"),
    [
        (AURORA, "COD", "needs_human", "needs_human", "needs_human", "needs_human"),
        (AURORA, "card", "needs_human", "needs_human", "needs_human", "needs_human"),
        (BYTEKART, "COD", "allowed", "allowed", "refused", "refused"),
        (BYTEKART, "bKash", "allowed", "allowed", "refused", "refused"),
        (GREENLEAF, "COD", "allowed", "allowed", "allowed", "refused"),
        (GREENLEAF, "card", "needs_human", "needs_human", "needs_human", "needs_human"),
    ],
)
def test_may_cancel(
    settings: Policy,
    payment: str,
    placed: str,
    packed: str,
    shipped: str,
    delivered: str,
) -> None:
    assert may_cancel(order("placed", payment), settings) == placed
    assert may_cancel(order("packed", payment), settings) == packed
    assert may_cancel(order("shipped", payment), settings) == shipped
    assert may_cancel(order("delivered", payment), settings) == delivered


@pytest.mark.parametrize(
    ("settings", "status", "expected"),
    [
        (AURORA, "placed", "needs_human"),
        (GREENLEAF, "placed", "needs_human"),
        (BYTEKART, "placed", "allowed"),
        (BYTEKART, "packed", "allowed"),
        (BYTEKART, "shipped", "refused"),
        (BYTEKART, "delivered", "refused"),
    ],
)
def test_may_change_address(settings: Policy, status: str, expected: str) -> None:
    assert may_change_address(order(status), settings) == expected


# ByteKart allows the most, so only the order itself can be the reason here
@pytest.mark.parametrize("rule", [may_cancel, may_change_address])
@pytest.mark.parametrize("status", ["cancelled", None])
def test_a_status_outside_the_steps_needs_a_human(rule, status) -> None:
    assert rule(order(status), BYTEKART) == "needs_human"


@pytest.mark.parametrize("rule", [may_cancel, may_change_address])
@pytest.mark.parametrize("hold", Hold)
def test_an_order_on_hold_always_needs_a_human(rule, hold: Hold) -> None:
    assert rule(order(holds=frozenset({hold})), BYTEKART) == "needs_human"
    assert not is_automatic_refund(order(holds=frozenset({hold})))


@pytest.mark.parametrize(
    ("payment", "total_bdt", "expected"),
    [
        ("bKash", 2000, True),
        ("card", 2000, True),
        ("bKash", 2001, False),
        ("COD", 1600, False),  # nothing was paid
        (None, 1600, False),
        ("bKash", None, False),
    ],
)
def test_is_automatic_refund(
    payment: str | None, total_bdt: int | None, expected: bool
) -> None:
    assert is_automatic_refund(order("placed", payment, total_bdt)) is expected
