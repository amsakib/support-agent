"""Which orders did the client's old system refund twice, how much, and why?

Reads the worker log of 18 December and prints the figures of deliverables/postmortem.md.
It needs only Python, no database and no packages.

A payment counts when the provider answered 200, and also when our side stopped waiting:
report.txt says that the provider completes slow requests.

The log shows requests and answers, not money. It shows no idempotency key, so every
completed request counts as a payment. If the old system did send a key, the provider
may have paid only once. So 12 orders is the most the log supports, and the provider's
own records must confirm it.

Run: python scripts/incident_report.py
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

LOG = Path(__file__).parents[1] / "data-pack" / "incident" / "worker.log"

TIMEOUT = "Retry after a timeout"
TWO_WORKERS = "Message handled by two workers"
UNKNOWN = "Another cause"


@dataclass(frozen=True)
class Event:
    worker: str
    name: str  # payment.request, payment.response, ...
    fields: dict[str, str]


@dataclass(frozen=True)
class DoubleRefund:
    order: str
    paid_by_mistake: int  # BDT, everything after the first payment
    cause: str


def read(lines: Iterable[str]) -> list[Event]:
    """One line is: time, worker, name, then key=value pairs."""
    events = []
    for line in lines:
        if line.strip():
            _time, worker, name, *pairs = line.split()
            fields = dict(pair.split("=", 1) for pair in pairs)
            events.append(Event(worker, name, fields))
    return events


def payments_by_order(events: Iterable[Event]) -> dict[str, list[Event]]:
    orders: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        if event.name.startswith("payment."):
            orders[event.fields["order"]].append(event)
    return orders


def double_refunds(events: Iterable[Event]) -> list[DoubleRefund]:
    found = []
    for order, payments in payments_by_order(events).items():
        answered = [p for p in payments if p.fields.get("status") == "200"]
        timeouts = [p for p in payments if p.fields.get("error") == "ReadTimeout"]
        times_paid = len(answered) + len(timeouts)
        if times_paid < 2:
            continue

        requests = [p for p in payments if p.name == "payment.request"]
        if timeouts:
            cause = TIMEOUT
        elif len({request.worker for request in requests}) > 1:
            cause = TWO_WORKERS
        else:
            cause = UNKNOWN
        amount = int(requests[0].fields["amount"])
        found.append(DoubleRefund(order, amount * (times_paid - 1), cause))
    return found


def summary(doubles: list[DoubleRefund], orders: int) -> str:
    total = sum(double.paid_by_mistake for double in doubles)
    lines = [
        "According to the log. The provider's records must confirm it.",
        "",
        f"Orders refunded:       {orders}",
        f"Orders refunded twice: {len(doubles)}",
        f"Paid by mistake:       BDT {total:,}",
    ]
    for cause in (TIMEOUT, TWO_WORKERS, UNKNOWN):
        group = [double for double in doubles if double.cause == cause]
        if group:
            amount = sum(double.paid_by_mistake for double in group)
            lines += ["", f"{cause}: {len(group)} orders, BDT {amount:,}"]
            lines += [f"  {d.order}  BDT {d.paid_by_mistake:,}" for d in group]
    return "\n".join(lines)


if __name__ == "__main__":
    log = read(LOG.read_text(encoding="utf-8").splitlines())
    print(summary(double_refunds(log), len(payments_by_order(log))))
