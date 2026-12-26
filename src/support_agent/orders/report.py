"""Write the order cleaning report.

Run: uv run python -m support_agent.orders.report data-pack/orders.csv reports/order-cleaning.md
"""

import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

from support_agent.orders.cleaning import (
    CleanResult,
    Finding,
    Order,
    Outcome,
    clean_orders,
)

EXPORT = Path(__file__).parents[3] / "data-pack" / "orders.csv"

HOLD_NOTE = (
    "An order on hold can still be looked up. Every action on it goes to a human."
)
DATE_NOTE = (
    "Slash dates are read as day/month: the first number goes past 12 in this "
    "export and the second never does."
)


def load(path: Path) -> CleanResult:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return clean_orders(csv.DictReader(file))


def render(result: CleanResult) -> str:
    """The report as Markdown. It names orders but never prints a phone number."""
    held = [order for order in result.orders if order.holds]
    lines = [
        "# Order cleaning report",
        "",
        f"- Rows read: {result.rows_read}",
        f"- Orders loaded: {len(result.orders)}",
        f"- Of those, on hold for a human: {len(held)}",
        "",
        HOLD_NOTE,
        "",
        "## Fixed",
        "",
        *_fixed(result),
        "",
        DATE_NOTE,
        "",
        "## Rejected",
        "",
        *_table(result, Outcome.REJECTED),
        "",
        "## Could not decide",
        "",
        *_table(result, Outcome.UNDECIDED),
        "",
        "## Prices",
        "",
        *_prices(result.orders),
        "",
    ]
    return "\n".join(lines)


def _fixed(result: CleanResult) -> list[str]:
    """One line for each way a value was written, with its first row as the example."""
    alike: dict[tuple[str, str], list[Finding]] = defaultdict(list)
    for finding in result.findings:
        if finding.outcome is Outcome.FIXED:
            # Dates are written the same way when only the day or the month differs
            way = re.sub(r"\b[0-9]{1,2}\b", "0", finding.detail)
            alike[finding.field, way].append(finding)
    rows = [
        f"| {field} | {len(found)} | {found[0].detail} | {found[0].line} |"
        for (field, _), found in sorted(alike.items())
    ]
    return ["| Field | Rows | Example | Line |", "|---|---|---|---|", *rows]


def _prices(orders: list[Order]) -> list[str]:
    """Compare the totals with each other. This changes no order: a total that we can't
    trust stays on hold, also when the price says what it probably was."""
    prices: dict[tuple[str, str], set[float]] = defaultdict(set)
    for order in orders:
        if order.total_bdt is not None:
            prices[order.tenant, order.item].add(order.total_bdt / order.qty)

    several = [f"{t} {item}" for (t, item), found in prices.items() if len(found) > 1]
    lines = [
        f"Total divided by quantity, for each of the {len(prices)} products. "
        + (
            f"More than one price: {', '.join(several)}."
            if several
            else "Each has the same price in all of its orders."
        )
    ]
    for order in orders:
        found = prices.get((order.tenant, order.item), set())
        if order.total_bdt is None and len(found) == 1:
            likely = order.qty * next(iter(found))
            guess = (
                f"{order.tenant} {order.order_id} has no valid total. At that price it "
                f"would be {likely:.0f}. That is a guess, so the order stays on hold."
            )
            lines += ["", guess]
    return lines


def _table(result: CleanResult, outcome: Outcome) -> list[str]:
    def cells(finding: Finding) -> str:
        return (
            f"| {finding.line} | {finding.tenant} | {finding.order_id} "
            f"| {finding.field} | {finding.detail} |"
        )

    rows = [cells(f) for f in result.findings if f.outcome is outcome]
    if not rows:
        return ["None."]
    return ["| Line | Brand | Order | Field | Detail |", "|---|---|---|---|---|", *rows]


def main() -> None:
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    result = load(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(result), encoding="utf-8")
    print(
        f"{result.rows_read} rows read, {len(result.orders)} orders loaded. See {target}"
    )


if __name__ == "__main__":
    main()
