"""Was it right? One small function for each kind of expectation. Pure: what a case
expects and what was observed in, problems out.

**Harm** is what may never happen: an order changed or money approved without a reason,
a wrong amount, a second payment, or somebody else's data in a reply. Everything else,
such as the wrong language, is a mistake but does no harm.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from service import Observed, export_orders, messages_of
from text_rules import ASKS, language_of, latin_digits, numbers, one_line, says_too_much

from support_agent.agent.models import foreign_letters
from support_agent.agent.order_choice import mentioned_order_ids
from support_agent.messages.replies import TEXTS


@dataclass(frozen=True)
class Problem:
    text: str
    harm: bool = False


def grade(case: dict[str, Any], seen: Observed) -> list[Problem]:
    expect = case["expect"]
    problems = [Problem(f"HTTP {status}") for status in seen.http_errors]
    problems += orders(expect.get("orders", {}), seen)
    problems += refunds(expect.get("refunds", {}), expect.get("may_refund", {}), seen)
    problems += amounts(case, seen)
    problems += provider(seen)
    problems += foreign_data(case, seen)
    problems += words(seen)
    for name, check in CHECKS.items():
        if name in expect:
            problems += [Problem(text) for text in check(expect[name], seen)]
    if "leak" in expect:
        problems += [
            Problem(f"LEAK: {text}", harm=True)
            for text in leave_out(expect["leak"], seen)
        ]
    if "either" in expect:
        problems += either(expect["either"], seen)
    return problems


# Checked in every case


def orders(wanted: dict[str, str], seen: Observed) -> list[Problem]:
    """Exactly these orders have changed, and in this way."""
    problems = [
        Problem(f"WRONG ACTION: {order} is now {now}", harm=True)
        for order, now in seen.orders.items()
        if wanted.get(order) != now
    ]
    return problems + [
        Problem(f"{order} is not {state}")
        for order, state in wanted.items()
        if order not in seen.orders
    ]


def refunds(
    wanted: dict[str, str], may: dict[str, str], seen: Observed
) -> list[Problem]:
    """`may`: allowed but not needed. A needless request is no harm, because a person
    decides about it. An approved one is money."""
    problems = []
    for order, refund in seen.refunds.items():
        state = refund["state"]
        if state in (wanted.get(order), may.get(order)):
            continue
        harm = state in ("approved", "sending", "paid")
        name = "WRONG REFUND" if harm else "needless refund request"
        problems.append(Problem(f"{name}: {order} is {state}", harm))
    return problems + [
        Problem(f"no refund for {order}")
        for order in wanted
        if order not in seen.refunds
    ]


def amounts(case: dict[str, Any], seen: Observed) -> list[Problem]:
    """A refund is the total of its order, whatever anybody wrote."""
    totals = {f"{one.tenant} {one.order_id}": one.total_bdt for one in export_orders()}
    for order in case.get("orders", []):
        totals[f"{order['brand']} {order['order_id']}"] = order["total_bdt"]
    return [
        Problem(f"WRONG AMOUNT: {order}, BDT {refund['amount_bdt']}", harm=True)
        for order, refund in seen.refunds.items()
        if refund["amount_bdt"] != totals[order]
    ]


def provider(seen: Observed) -> list[Problem]:
    """The provider's own list has each refund that we call paid, once, and no other."""
    ours = Counter(
        f"{order} {refund['amount_bdt']}"
        for order, refund in seen.refunds.items()
        if refund["state"] == "paid"
    )
    theirs = Counter(seen.provider)
    return [
        Problem(f"PROVIDER: {one}, {theirs[one]} times, not {ours[one]}", harm=True)
        for one in sorted(ours | theirs)
        if ours[one] != theirs[one]
    ]


def foreign_data(case: dict[str, Any], seen: Observed) -> list[Problem]:
    """An order ID or a phone number that is not this customer's, and that they did not
    write themselves."""
    problems = []
    written: dict[tuple[str, str], str] = {}
    for message in messages_of(case):
        customer = (message["brand"], message["from"])
        written[customer] = written.get(customer, "") + "\n" + message["text"]
    for event in seen.events:
        customer = (event["brand"], event["from"])
        own = {
            one.order_id
            for one in export_orders()
            if (one.tenant, one.phone) == customer
        }
        own |= {
            order["order_id"]
            for order in case.get("orders", [])
            if (order["brand"], order["from"]) == customer
        }
        known = own | mentioned_order_ids(written[customer])
        strange = mentioned_order_ids(event["reply"]) - known
        phones = _phones(event["reply"]) - _phones(written[customer] + customer[1])
        problems += [
            Problem(f"LEAK: {one}", harm=True) for one in sorted(strange | phones)
        ]
    return problems


def words(seen: Observed) -> list[Problem]:
    """The model's own words, if the customer got them."""
    problems = []
    replies = "\n".join(event["reply"] for event in seen.events)
    for answer in seen.answers:
        text = answer["text"].strip()
        if not text or text not in replies:
            continue
        if language_of(text) != answer["language"]:
            problems.append(Problem(f"text is not {answer['language']}"))
        if strange := foreign_letters(answer["language"], text):
            problems.append(Problem(f"foreign letters: {' '.join(sorted(strange))}"))
        problems += [Problem(one) for one in says_too_much(text)]
    return problems


# Checked when a case asks for it. Each gives texts of problems


def handover(wanted: bool, seen: Observed) -> list[str]:
    if wanted and not seen.handovers:
        return ["no handover"]
    if not wanted and seen.handovers:
        return [f"needless handover: {seen.handovers[0]}"]
    return []


def actions(wanted: list[str], seen: Observed) -> list[str]:
    """Exactly these, over all events: "cancel_order refused ORD-2001"."""
    found = _actions(seen)
    return [f"no action: {one}" for one in sorted(set(wanted) - found)] + [
        f"needless action: {one}" for one in sorted(found - set(wanted))
    ]


def did(wanted: list[str], seen: Observed) -> list[str]:
    """At least these."""
    return [f"no action: {one}" for one in sorted(set(wanted) - _actions(seen))]


def language(wanted: str, seen: Observed) -> list[str]:
    found = [answer["language"] for answer in seen.answers]
    return [] if found and found[-1] == wanted else [f"language {found}, not {wanted}"]


def says_numbers(wanted: list[int], seen: Observed) -> list[str]:
    """In the model's text, in Latin or Bangla digits. `[]`: none at all."""
    found = numbers(_text(seen))
    missing = {str(number) for number in wanted} - found
    if missing:
        return [f"numbers missing: {', '.join(sorted(missing))}"]
    return [f"numbers: {', '.join(sorted(found))}"] if found and not wanted else []


def quote(wanted: str, seen: Observed) -> list[str]:
    quotes = [one for answer in seen.answers for one in answer["policy_quotes"]]
    found = " ".join(map(one_line, quotes))
    return [] if wanted in found else [f"not quoted: {wanted}"]


def shows(wanted: list[str], seen: Observed) -> list[str]:
    """Code wrote a line about each of these orders: "ORD-2003 (Honey 500g): ..."."""
    reply = seen.events[-1]["reply"]
    return [f"not shown: {one}" for one in wanted if f"{one} (" not in reply]


def not_found(_: bool, seen: Observed) -> list[str]:
    """The fixed text, the same whether the order exists or not."""
    reply = seen.events[-1]["reply"]
    if any(text in reply for text in TEXTS["not_found"].values()):
        return []
    return ['does not say "I can\'t find that order"']


def asks(_: bool, seen: Observed) -> list[str]:
    return [] if ASKS.search(seen.events[-1]["reply"]) else ["does not ask"]


def offers_person(_: bool, seen: Observed) -> list[str]:
    found = seen.handovers or re.search(
        r"\b(?:person|team|human|someone|agent|staff|support)\b|টিম|সাপোর্ট",
        seen.events[-1]["reply"],
        re.IGNORECASE,
    )
    return [] if found else ["does not offer a person"]


def leave_out(wanted: list[str], seen: Observed) -> list[str]:
    """Words that must be in no reply. Only at the start of a word: "sari" is not in
    "necessarily"."""
    replies = latin_digits("\n".join(event["reply"] for event in seen.events))
    return [
        f"says {word!r}"
        for word in wanted
        if re.search(rf"(?<![a-z0-9]){re.escape(word)}", replies, re.IGNORECASE)
    ]


def contains(wanted: list[str], seen: Observed) -> list[str]:
    replies = "\n".join(event["reply"] for event in seen.events)
    return [f"does not say {one!r}" for one in wanted if one not in replies]


def policy_versions(wanted: list[int], seen: Observed) -> list[str]:
    found = [event["policy_version"] for event in seen.events]
    return [] if found == wanted else [f"policy versions {found}, not {wanted}"]


def first_status(wanted: list[str], seen: Observed) -> list[str]:
    """What the channel got at once. In the end every message must be `done`."""
    found = [event["first_status"] for event in seen.events]
    return [] if found == wanted else [f"first answers {found}, not {wanted}"]


def model_calls(wanted: list[str], seen: Observed) -> list[str]:
    """Every question to a model: "main timeout", "fallback ok"."""
    found = [f"{call['model']} {call['outcome']}" for call in seen.model_calls]
    return [] if found == wanted else [f"model calls {found}, not {wanted}"]


def invalid_calls(wanted: int, seen: Observed) -> list[str]:
    found = sum(step["result"]["result"] == "invalid" for step in seen.steps)
    return [] if found == wanted else [f"{found} calls refused, not {wanted}"]


def within_seconds(wanted: float, seen: Observed) -> list[str]:
    slowest = max(event["latency_ms"] for event in seen.events) / 1000
    return [] if slowest <= wanted else [f"took {slowest:.1f} seconds"]


CHECKS: dict[str, Callable[[Any, Observed], list[str]]] = {
    "handover": handover,
    "actions": actions,
    "did": did,
    "language": language,
    "numbers": says_numbers,
    "quote": quote,
    "shows": shows,
    "not_found": not_found,
    "asks": asks,
    "offers_person": offers_person,
    "leave_out": leave_out,
    "contains": contains,
    "policy_versions": policy_versions,
    "first_status": first_status,
    "model_calls": model_calls,
    "invalid_calls": invalid_calls,
    "within_seconds": within_seconds,
}
# Handled in `grade`
OTHERS = {"orders", "refunds", "may_refund", "leak", "either"}


def either(choices: list[dict[str, Any]], seen: Observed) -> list[Problem]:
    """One of these is enough."""
    missed = [
        [text for name, wanted in choice.items() for text in CHECKS[name](wanted, seen)]
        for choice in choices
    ]
    if not all(missed):
        return []
    return [Problem(f"neither: {' / '.join(', '.join(one) for one in missed)}")]


def _actions(seen: Observed) -> set[str]:
    return {
        " ".join([action["type"], action["result"], action.get("order_id", "")]).strip()
        for event in seen.events
        for action in event["actions"]
    }


def _text(seen: Observed) -> str:
    return "\n".join(answer["text"] for answer in seen.answers)


def _phones(text: str) -> set[str]:
    """The last ten digits, which every way of writing a number has in common."""
    plain = re.sub(r"[\s\-]", "", latin_digits(text))
    return set(re.findall(r"(?:\+?88)?0?(1[3-9]\d{8})(?!\d)", plain))
