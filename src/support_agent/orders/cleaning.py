"""Clean the client's order export.

`clean_orders` is a pure function: rows in, orders and findings out. It never
guesses. A value it can't trust becomes None and puts a *hold* on the order. The
customer can still look a held order up, but later code must send every action on
it to a human.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum

TENANTS = {"aurora", "bytekart", "greenleaf"}
STATUSES = {"placed", "packed", "shipped", "delivered", "cancelled"}
PAYMENTS = {"bkash": "bKash", "card": "card", "cod": "COD"}

ISO_DATE = "%Y-%m-%d"
# Slash dates are read as day/month. In this export the first number goes past 12
# and the second never does, and month/day would put orders outside December.
DATE_FORMATS = (ISO_DATE, "%d/%m/%Y", "%d %b %Y")


class Outcome(StrEnum):
    FIXED = "fixed"
    REJECTED = "rejected"
    UNDECIDED = "undecided"


class Hold(StrEnum):
    """Why an order needs a human before anything is done with it."""

    STATUS_UNKNOWN = "status_unknown"
    TOTAL_INVALID = "total_invalid"
    DATE_INVALID = "date_invalid"
    PAYMENT_UNKNOWN = "payment_unknown"
    POSSIBLE_DOUBLE_ORDER = "possible_double_order"
    CONFLICTING_ROWS = "conflicting_rows"


@dataclass(frozen=True)
class Order:
    tenant: str
    order_id: str
    phone: str
    item: str
    qty: int
    total_bdt: int | None
    order_date: date | None
    status: str | None
    payment: str | None
    holds: frozenset[Hold] = frozenset()

    @property
    def key(self) -> tuple[str, str]:
        """Order IDs repeat across brands, so an ID alone never names an order."""
        return (self.tenant, self.order_id)

    def with_hold(self, hold: Hold) -> "Order":
        return replace(self, holds=self.holds | {hold})


@dataclass(frozen=True)
class Finding:
    line: int
    tenant: str
    order_id: str
    outcome: Outcome
    field: str
    detail: str


@dataclass(frozen=True)
class CleanResult:
    rows_read: int
    orders: list[Order]
    findings: list[Finding]


def parse_phone(raw: str) -> str | None:
    """Return a Bangladeshi mobile number as +8801XXXXXXXXX, or None.

    The phone is the customer's identity, so a number without 0 or 880 in front
    is refused rather than assumed to be Bangladeshi."""
    match = re.fullmatch(r"(?:\+?880|0)(1[3-9][0-9]{8})", re.sub(r"[\s-]", "", raw))
    return f"+880{match[1]}" if match else None


def _hide_number(raw: str) -> str:
    """How a phone was written, without saying whose it is: 01XXX-XXXXXX."""
    start = re.match(r"(?:\+?880|0)1", raw)
    shown = start.end() if start else 0
    return raw[:shown] + re.sub(r"[0-9]", "X", raw[shown:])


def parse_date(raw: str) -> date | None:
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(raw, date_format).date()
        except ValueError:
            continue
    return None


def parse_positive_int(raw: str) -> int | None:
    return int(raw) if re.fullmatch(r"[0-9]+", raw) and int(raw) > 0 else None


def clean_orders(rows: Iterable[Mapping[str, str | None]]) -> CleanResult:
    orders: dict[tuple[str, str], Order] = {}
    findings: list[Finding] = []
    first_line: dict[tuple[str, str], int] = {}
    rows_read = 0

    for line, raw in enumerate(rows, start=2):  # line 1 is the header
        rows_read += 1
        order, row_findings = _clean_row(line, raw)
        if order is None:
            findings += row_findings
            continue

        existing = orders.get(order.key)
        if existing is None:
            orders[order.key] = order
            first_line[order.key] = line
            findings += row_findings
        elif existing == order:
            detail = f"exact repeat of line {first_line[order.key]}, dropped"
            findings.append(_finding(line, order, Outcome.REJECTED, "row", detail))
        else:
            orders[order.key] = existing.with_hold(Hold.CONFLICTING_ROWS)
            detail = (
                f"disagrees with line {first_line[order.key]} on the same order; "
                "first row kept, order on hold"
            )
            findings.append(_finding(line, order, Outcome.UNDECIDED, "row", detail))

    _hold_possible_double_orders(orders, first_line, findings)
    findings.sort(key=lambda finding: finding.line)
    return CleanResult(rows_read, list(orders.values()), findings)


def _clean_row(
    line: int, raw: Mapping[str, str | None]
) -> tuple[Order | None, list[Finding]]:
    """Clean one row. No order comes back when we can't tell whose it is or what
    was bought, because then nobody could safely be shown it."""
    row = {name: (value or "").strip() for name, value in raw.items() if name}
    tenant = row.get("tenant", "").lower()
    order_id = row.get("order_id", "").upper()
    findings: list[Finding] = []
    holds: set[Hold] = set()

    def note(outcome: Outcome, field: str, detail: str) -> None:
        findings.append(Finding(line, tenant, order_id, outcome, field, detail))

    def hold(reason: Hold, outcome: Outcome, field: str, detail: str) -> None:
        holds.add(reason)
        note(outcome, field, detail)

    phone = parse_phone(row.get("phone", ""))
    qty = parse_positive_int(row.get("qty", ""))
    item = row.get("item", "")
    unusable = [
        name
        for name, usable in {
            "tenant": tenant in TENANTS,
            "order_id": re.fullmatch(r"ORD-[0-9]+", order_id) is not None,
            "phone": phone is not None,
            "item": bool(item),
            "qty": qty is not None,
        }.items()
        if not usable
    ]
    if unusable or phone is None or qty is None:
        note(Outcome.REJECTED, "row", f"unusable {', '.join(unusable)}")
        return None, findings

    if phone != row["phone"]:
        detail = f"{_hide_number(row['phone'])} rewritten as +8801XXXXXXXXX"
        note(Outcome.FIXED, "phone", detail)

    raw_date = row.get("order_date", "")
    order_date = parse_date(raw_date)
    if order_date is None:
        detail = f"{raw_date!r} is not a real date; value dropped, order on hold"
        hold(Hold.DATE_INVALID, Outcome.REJECTED, "order_date", detail)
    elif order_date.isoformat() != raw_date:
        note(Outcome.FIXED, "order_date", f"{raw_date!r} read as {order_date}")

    raw_total = row.get("total_bdt", "")
    total = parse_positive_int(raw_total)
    if total is None:
        detail = f"{raw_total!r} is not a valid total; value dropped, order on hold"
        hold(Hold.TOTAL_INVALID, Outcome.REJECTED, "total_bdt", detail)

    raw_status = row.get("status", "")
    status = raw_status.lower() if raw_status.lower() in STATUSES else None
    if status is None:
        detail = f"status is {raw_status!r}; order on hold"
        hold(Hold.STATUS_UNKNOWN, Outcome.UNDECIDED, "status", detail)

    raw_payment = row.get("payment", "")
    payment = PAYMENTS.get(raw_payment.lower())
    if payment is None:
        detail = f"payment is {raw_payment!r}; order on hold"
        hold(Hold.PAYMENT_UNKNOWN, Outcome.UNDECIDED, "payment", detail)

    order = Order(
        tenant=tenant,
        order_id=order_id,
        phone=phone,
        item=item,
        qty=qty,
        total_bdt=total,
        order_date=order_date,
        status=status,
        payment=payment,
        holds=frozenset(holds),
    )
    return order, findings


def _hold_possible_double_orders(
    orders: dict[tuple[str, str], Order],
    first_line: Mapping[tuple[str, str], int],
    findings: list[Finding],
) -> None:
    """Hold orders with different IDs but the same customer, item, quantity and day.
    They may be one order entered twice or two real ones.

    The total is not compared: an invalid one, such as a negative copy of the other
    order's total, is a reason to look at both and not a reason to skip them."""
    alike: dict[tuple[object, ...], list[Order]] = defaultdict(list)
    for order in orders.values():
        if order.order_date is not None:
            same = (order.tenant, order.phone, order.item, order.qty, order.order_date)
            alike[same].append(order)

    for group in alike.values():
        if len(group) < 2:
            continue
        for order in group:
            others = ", ".join(
                f"{o.order_id} (paid by {o.payment or 'unknown'})"
                for o in group
                if o.key != order.key
            )
            orders[order.key] = order.with_hold(Hold.POSSIBLE_DOUBLE_ORDER)
            detail = f"same customer, item, quantity and day as {others}; both on hold"
            findings.append(
                _finding(first_line[order.key], order, Outcome.UNDECIDED, "row", detail)
            )


def _finding(
    line: int, order: Order, outcome: Outcome, field: str, detail: str
) -> Finding:
    return Finding(line, order.tenant, order.order_id, outcome, field, detail)
