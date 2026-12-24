"""What a brand's policy lets code do without a human.

Pure functions: an order and the settings in, a verdict out. They never read the
policy text. Read this file first when asking "why did it do that?"
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from support_agent.config import AUTOMATIC_REFUND_LIMIT_BDT
from support_agent.orders.cleaning import Order

# The way of an order. `cancelled` is not on it, so it never gets past a rule.
STEPS = ("placed", "packed", "shipped", "delivered")

PREPAID = {"bKash", "card"}


@dataclass(frozen=True)
class Policy:
    """One version. An empty setting means "ask a human", never "allowed"."""

    tenant: str
    version: int
    effective_from: datetime
    body: str  # the whole document, for the model
    cancel_until: str | None  # the first step at which it is too late
    cancel_payment: str | None  # "any" or "COD"
    address_until: str | None


class Verdict(StrEnum):
    ALLOWED = "allowed"
    REFUSED = "refused"
    NEEDS_HUMAN = "needs_human"


def may_cancel(order: Order, policy: Policy) -> Verdict:
    # The payment first: for a payment that the policy does not mention, it gives
    # no answer at all, not even "too late".
    if policy.cancel_payment not in ("any", order.payment):
        return Verdict.NEEDS_HUMAN
    return _before(order, policy.cancel_until)


def may_change_address(order: Order, policy: Policy) -> Verdict:
    return _before(order, policy.address_until)


def is_automatic_refund(order: Order) -> bool:
    """May the refund of a cancellation that the policy allows be paid without a
    human? `create_refund` checks the amount and the holds once more."""
    return (
        not order.holds
        and order.payment in PREPAID
        and order.total_bdt is not None
        and order.total_bdt <= AUTOMATIC_REFUND_LIMIT_BDT
    )


def _before(order: Order, limit: str | None) -> Verdict:
    if order.holds or order.status not in STEPS or limit is None:
        return Verdict.NEEDS_HUMAN
    if STEPS.index(order.status) >= STEPS.index(limit):
        return Verdict.REFUSED
    return Verdict.ALLOWED
