"""Write the order cleaning report.

Run: uv run python -m support_agent.orders.report data-pack/orders.csv reports/order-cleaning.md
"""

import csv
import sys
from collections import Counter
from pathlib import Path

from support_agent.orders.cleaning import CleanResult, Finding, Outcome, clean_orders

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
        "| Field | Rows |",
        "|---|---|",
    ]
    fixed = Counter(f.field for f in result.findings if f.outcome is Outcome.FIXED)
    lines += [f"| {field} | {count} |" for field, count in sorted(fixed.items())]
    lines += [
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
    ]
    return "\n".join(lines)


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
