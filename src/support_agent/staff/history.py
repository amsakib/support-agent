"""Who decided what, from which facts, and when. For the conversation and the test chat.

Everything is read from the audit log, as it was saved at that moment. Nothing is worked
out again: a rule or a policy may have changed since then.
"""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row

from support_agent.refunds.states import Refund

REFUND_TEXTS = {
    "refund_needs_approval": "Asked for. A person must decide",
    "refund_approved": "Approved",
    "refund_rejected": "Rejected",
    "refund_reopened": "Opened again",
    "refund_recheck": "Sent to be checked again",
    "refund_paid": "Paid",
    "refund_unresolved": "Payment not confirmed",
    "refund_settled": "Settled by hand",
}


@dataclass(frozen=True)
class Step:
    """One tool call: the model asked, and code decided."""

    tool: str
    asked: str
    result: str
    facts: str


@dataclass(frozen=True)
class Calls:
    """The calls to models for one run. The failed ones too."""

    count: int
    fallback: bool
    cost_usd: Decimal | None  # None when no provider told us


@dataclass(frozen=True)
class Answer:
    """How one reply came about. A message that waited for an earlier one has two."""

    id: int  # the same for messages that were answered together
    at: datetime
    events: list[int]
    steps: list[Step]
    why: str | None  # why a person got it, or why the model's text was not sent
    quotes: list[str]  # lines of the policy, copied by the model
    policy_version: int | None
    model: str | None
    prompt_version: str | None
    calls: Calls | None


@dataclass(frozen=True)
class Entry:
    """One line in the history of a refund."""

    at: datetime
    who: str
    what: str
    facts: str


def answers(
    conn: psycopg.Connection, events: Collection[int]
) -> dict[int, list[Answer]]:
    """For each message its answers, the oldest first. `events` are all messages of one
    customer, so a run that answered several of them is always found."""
    with conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "select id, at, event, actor, decision, inputs, policy_version, model,"
            " prompt_version from audit_log"
            " where event = any(%s) and refund_id is null and actor_type <> 'approver'"
            " order by id",
            [list(events)],
        ).fetchall()
    calls = _calls(conn, events)
    steps: dict[int, list[Step]] = defaultdict(list)
    found: dict[int, list[Answer]] = defaultdict(list)
    for row in rows:
        inputs = row["inputs"]
        if "step" in inputs:  # a tool. The run's answer comes after its tools
            steps[row["event"]].append(_step(row["actor"], inputs))
            continue
        by_a_run = "events" in inputs  # and not by the worker, which gave up waiting
        answer = Answer(
            id=row["id"],
            at=row["at"],
            events=inputs.get("events", [row["event"]]),
            steps=steps[row["event"]] if by_a_run else [],
            why=inputs.get("why"),
            quotes=(inputs.get("answer") or {}).get("policy_quotes", []),
            policy_version=row["policy_version"],
            model=row["model"],
            prompt_version=row["prompt_version"],
            calls=calls.get(row["event"]) if by_a_run else None,
        )
        for event in answer.events:
            found[event].append(answer)
    return found


def refund_history(conn: psycopg.Connection, refund: Refund) -> list[Entry]:
    """Who asked, who decided, every payment attempt, and the provider's answer."""
    entries = [
        Entry(
            at,
            {"approver": actor, "worker": "Payment worker"}.get(actor_type, "Code"),
            REFUND_TEXTS.get(decision, decision),
            words(inputs),
        )
        for at, actor_type, actor, decision, inputs in conn.execute(
            "select at, actor_type, actor, decision, inputs from audit_log"
            " where refund_id = %s order by id",
            [refund.id],
        )
    ]
    attempts = conn.execute(
        "select started_at, finished_at, outcome from refund_attempts"
        " where refund_id = %s order by id",
        [refund.id],
    ).fetchall()
    for number, (started, finished, outcome) in enumerate(attempts, 1):
        took = (
            f"took {(finished - started).total_seconds():.1f} seconds"
            if finished
            else "no answer yet"
        )
        what = f"Payment attempt {number}: {outcome.replace('_', ' ')}"
        entries.append(Entry(started, "Payment worker", what, took))
    return sorted(entries, key=lambda entry: entry.at)


def words(value: Any) -> str:
    """Saved facts as one line of text: "order id: ORD-2001, reason: damaged"."""
    match value:
        case dict():
            parts = [
                f"{name.replace('_', ' ')}: {words(one)}"
                for name, one in value.items()
                if one not in (None, [], {}, "")
            ]
            return ", ".join(parts)
        case list():
            return "; ".join(words(one) for one in value)
        case bool():
            return "yes" if value else "no"
        case _:
            return str(value)


def _step(tool: str, inputs: dict[str, Any]) -> Step:
    result = dict(inputs["result"])
    decided = result.pop("result")
    return Step(
        tool=tool.replace("_", " "),
        asked=words(inputs["arguments"]),
        result=decided.replace("_", " "),
        facts=words(result),
    )


def _calls(conn: psycopg.Connection, events: Collection[int]) -> dict[int, Calls]:
    rows = conn.execute(
        "select run_event, count(*), bool_or(is_fallback), sum(cost_usd)"
        " from model_calls where run_event = any(%s) group by run_event",
        [list(events)],
    )
    return {event: Calls(*numbers) for event, *numbers in rows}
