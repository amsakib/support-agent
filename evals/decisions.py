"""How often does the model choose the right thing to do? Precision and recall.

    uv run --env-file .env python evals/decisions.py               70 messages, USD 0.03
    uv run --env-file .env python evals/decisions.py --held-back   30 more, USD 0.01

For a decision such as `cancel_order`:

    precision   it chose it: how often was that right?
    recall      it was needed: how often did it choose it?

Low precision for `cancel_order` means orders cancelled that nobody wanted cancelled. Low
recall for `handover_to_human` means customers who get no help. These two matter most.

It is a report and not a gate. With about 20 messages for each decision one mistake moves
a number by five points, so each number has its range.
"""

import argparse
import math
import os
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from run import AT_ONCE, load, play_all, save
from service import Observed, start_services

DECISIONS = (
    "cancel_order",
    "change_address",
    "request_refund",
    "handover_to_human",
    "no_action",
)
FAILED = "no answer"  # no model could answer, so code gave it to a person

FILES = {"decisions": "decisions.yaml", "held_back": "held_back.yaml"}


@dataclass(frozen=True)
class Choice:
    """One message: what was wanted, and what the model called."""

    case: str
    want: str  # "cancel_order ORD-1005", "no_action"
    chosen: frozenset[str]  # usually one


@dataclass(frozen=True)
class Score:
    """`right` of `total`."""

    right: int
    total: int

    @property
    def share(self) -> float | None:
        return self.right / self.total if self.total else None

    @property
    def range(self) -> tuple[float, float] | None:
        """Where the true share is, with 95% confidence (Wilson). 19 of 20 can mean
        anything from 76% to 99%."""
        if not self.total:
            return None
        z, n, p = 1.96, self.total, self.right / self.total
        middle = p + z * z / (2 * n)
        spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        whole = 1 + z * z / n
        return max(0.0, (middle - spread) / whole), min(1.0, (middle + spread) / whole)


@cache
def load_messages(name: str) -> dict[str, dict[str, Any]]:
    file = Path(__file__).with_name(FILES[name])
    rows = yaml.safe_load(file.read_text(encoding="utf-8"))
    return {row["id"]: row for row in rows}


def as_case(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "brand": row["brand"],
        "from": row["from"],
        "messages": [{"text": row["text"]}],
    }


def chosen_by_model(seen: Observed) -> frozenset[str]:
    """The model's own calls. What code did with them does not matter here."""
    calls = {
        f"{step['tool']} {step['result'].get('order_id', '')}".strip()
        for step in seen.steps
        if step["tool"] != "find_my_orders" and step["result"]["result"] != "invalid"
    }
    if calls:
        return frozenset(calls)
    return frozenset({"no_action" if seen.answers else FAILED})


def choices(name: str) -> list[Choice]:
    """From the saved results."""
    rows = load_messages(name)
    return [
        Choice(one.case, rows[one.case]["want"], chosen_by_model(one.seen))
        for one in load(name)
    ]


def precision(decision: str, found: Iterable[Choice]) -> Score:
    chosen = [one for one in found if decision in map(_tool, one.chosen)]
    return Score(sum(_is_right(one, decision) for one in chosen), len(chosen))


def recall(decision: str, found: Iterable[Choice]) -> Score:
    wanted = [one for one in found if _tool(one.want) == decision]
    return Score(sum(_is_right(one, decision) for one in wanted), len(wanted))


def confusion(found: Iterable[Choice]) -> Counter[tuple[str, str]]:
    """(wanted, chosen) -> how often. The right tool for the wrong order is not on the
    diagonal, see `mistakes`."""
    return Counter(
        (_tool(one.want), tool) for one in found for tool in {*map(_tool, one.chosen)}
    )


def mistakes(found: Iterable[Choice]) -> list[Choice]:
    return [one for one in found if one.chosen != {one.want}]


def _is_right(one: Choice, decision: str) -> bool:
    """The right tool for the wrong order is wrong, and so is one right call beside a
    wrong one of the same tool."""
    return {call for call in one.chosen if _tool(call) == decision} == {one.want}


def _tool(call: str) -> str:
    return call.split(" ")[0] if call != FAILED else FAILED


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--held-back", action="store_true")
    options = parser.parse_args()
    name = "held_back" if options.held_back else "decisions"

    from report import write

    names = [f"support_agent_eval_{number + 1}" for number in range(AT_ONCE)]
    services = start_services(os.environ["DATABASE_URL"], names)
    jobs = [(as_case(row), 1) for row in load_messages(name).values()]
    save(name, play_all(services, jobs, os.environ["OPENROUTER_API_KEY"]))
    write()
    found = choices(name)
    for decision in DECISIONS:
        p, r = precision(decision, found), recall(decision, found)
        print(f"{decision}: precision {p.right}/{p.total}, recall {r.right}/{r.total}")


if __name__ == "__main__":
    main()
