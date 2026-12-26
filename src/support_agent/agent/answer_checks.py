"""May the customer see what the model wrote?

Code writes the facts about orders and actions. The model writes the rest, so here its
text is compared with the policy. Pure functions: no database, no network, no clock.

What this cannot see: a wrong sentence without a number, and a right number with a wrong
unit. "7 years" passes when the quoted line says "7 days".
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Any

from support_agent.agent.models import FinalAnswer
from support_agent.agent.order_choice import mentioned_order_ids
from support_agent.orders.cleaning import Order

# In English, Banglish and Bangla
NUMBER_WORDS = {
    1: ["one", "ek", "এক"],
    2: ["two", "dui", "দুই", "দু"],
    3: ["three", "tin", "তিন"],
    4: ["four", "char", "চার"],
    5: ["five", "pach", "panch", "paanch", "পাঁচ"],
    6: ["six", "choy", "chhoy", "ছয়"],
    7: ["seven", "shat", "saat", "sat", "সাত"],
    8: ["eight", "aat", "আট"],  # not "at", which is an English word
    9: ["nine", "noy", "নয়"],
    10: ["ten", "dosh", "dash", "দশ"],
    11: ["eleven", "egaro", "এগারো"],
    12: ["twelve", "baro", "বারো"],
    14: ["fourteen", "choddo", "চৌদ্দ"],
    15: ["fifteen", "ponero", "পনেরো", "পনের"],
    18: ["eighteen", "atharo", "আঠারো"],
    20: ["twenty", "bish", "বিশ"],
    24: ["twenty four", "chobbish", "চব্বিশ"],
    30: ["thirty", "tirish", "trish", "ত্রিশ", "তিরিশ"],
    48: ["forty eight", "atchollish", "আটচল্লিশ"],
    60: ["sixty", "ষাট"],
    90: ["ninety", "nobboi", "নব্বই"],
}

# What a policy counts. The start of the word is enough: "days", "diner", "দিনের"
UNITS = [
    *["day", "week", "month", "year", "hour", "hundred", "thousand", "taka", "percent"],
    *["din", "shoptah", "soptah", "mash", "bochor", "bochhor", "bosor", "ghonta"],
    *["shoto", "hajar", "দিন", "সপ্তাহ", "মাস", "বছর", "ঘণ্টা", "ঘন্টা", "টাকা", "শত", "হাজার"],
]


def check(
    answer: FinalAnswer,
    policy: str,
    own_orders: Sequence[Order],
    customer_texts: Iterable[str],
) -> list[str]:
    """What is wrong with this answer, in words for our staff. Empty: it may be sent."""
    problems = [
        f"quote is not in the policy: {quote[:80]!r}"
        for quote in answer.policy_quotes
        if not is_quoted_from(policy, quote)
    ]

    text = answer.text
    for order in own_orders:
        # "Honey 500g": this number is a name and not a rule
        text = re.sub(re.escape(order.item), " ", text, flags=re.IGNORECASE)
    # A number that the customer wrote is no excuse. Otherwise "2 year warranty?" could
    # be answered with "yes, 2 years"
    unproven = _numbers(text) - _numbers(" ".join(answer.policy_quotes))
    if unproven:
        listed = ", ".join(map(str, sorted(unproven)))
        problems.append(f"number is not in a quote: {listed}")

    known = {order.order_id for order in own_orders}
    known |= mentioned_order_ids(" \n ".join(customer_texts))
    if strange := mentioned_order_ids(answer.text) - known:
        problems.append(f"not this customer's order: {', '.join(sorted(strange))}")
    return problems


def adds_nothing(answer: FinalAnswer, steps: Iterable[dict[str, Any]]) -> bool:
    """Our team has the request, and code has said what happens next. What the model adds
    then is often a promise such as "they will call you". Only a rule with its quote or a
    question is worth sending."""
    return (
        any(_is_with_our_team(step["result"]) for step in steps)
        and not answer.policy_quotes
        and "?" not in answer.text
    )


def _is_with_our_team(result: dict[str, Any]) -> bool:
    if result["result"] in ("needs_approval", "needs_human", "handed_over"):
        return True
    # A cancelled order whose refund waits for a person
    refund = result.get("refund")
    return bool(refund) and refund["state"] == "needs_approval"


def is_quoted_from(policy: str, quote: str) -> bool:
    """One or more whole lines, one after the other. Only spaces and the dash of a list
    may differ. A part of a line is not enough: "2" is in many of them."""
    rules = [line for line in _lines(policy) if not line.startswith(("#", "Updated:"))]
    wanted = _lines(quote)
    return bool(wanted) and any(
        rules[start : start + len(wanted)] == wanted for start in range(len(rules))
    )


def _lines(text: str) -> list[str]:
    lines = [
        " ".join(line.split()).removeprefix("-").strip()
        for line in _same_letters(text).splitlines()
    ]
    return [line for line in lines if line]


def _numbers(text: str) -> set[int]:
    """Digits always, in any script. Number words only before something that a policy
    counts: "one of our team" is no rule, and "noy" also means "not"."""
    text = _same_letters(text).lower()
    text = re.sub(r"\bord[\s\-–]*\d+", " ", text)  # order IDs have their own check
    text = re.sub(r"(?<=\d),(?=\d)", "", text)  # 6,800
    found = {int(digits) for digits in re.findall(r"\d+", text)}
    found |= {VALUES[re.sub(GAP, " ", word)] for word in WORDS.findall(text)}
    return found | ({1} if A_UNIT.search(text) else set())


def _same_letters(text: str) -> str:
    """Bangla letters such as য় can be stored in two ways that look the same."""
    return unicodedata.normalize("NFC", text)


GAP = r"[\s\-]+"
VALUES = {
    _same_letters(word): value
    for value, words in NUMBER_WORDS.items()
    for word in words
}
# The longest first, so that "twenty four" is not read as "twenty"
NUMBER = "|".join(sorted(VALUES, key=len, reverse=True)).replace(" ", GAP)
UNIT = "|".join(map(_same_letters, UNITS))
# "two years", "two-year", "dui bochorer", "দুইদিন", and with one word between them:
# "two full years". That word is not a number itself: in "one two-year plan" it is 2
WORDS = re.compile(
    rf"(?<!\w)({NUMBER})(?:{GAP}(?!(?:{NUMBER})\b)[^\W\d]+{GAP}|[\s\-]*)(?:{UNIT})"
)
A_UNIT = re.compile(rf"\ban?{GAP}(?:{UNIT})")  # "a year"
