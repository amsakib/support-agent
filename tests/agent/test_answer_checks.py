"""What a model may write to a customer. No database."""

from pathlib import Path
from typing import Any

import pytest

from support_agent.agent.answer_checks import adds_nothing, check
from support_agent.agent.fake_model import SCRIPTS
from support_agent.agent.models import FINAL_ANSWER, FinalAnswer
from support_agent.orders.cleaning import Order

POLICIES = Path(__file__).parents[2] / "data-pack" / "policies"
BYTEKART = (POLICIES / "bytekart.md").read_text(encoding="utf-8")
GREENLEAF = (POLICIES / "greenleaf.md").read_text(encoding="utf-8")

WARRANTY = "- Warranty: brand warranty as printed on the box."
WARRANTY += " Support staff must not state a duration."
RETURNS = "- Returns: 7 days, sealed box only, except for dead-on-arrival units."
ADDRESS = "- Address change: only before shipping."
DELIVERY = "- Delivery: 2-3 days in Dhaka, 4-6 days outside Dhaka."


def order(order_id: str, item: str) -> Order:
    return Order(
        "bytekart", order_id, "+8801711000003", item, 1, 100, None, "placed", "COD"
    )


MONITOR = order("ORD-2001", "27-inch monitor")


def problems(
    text: str, *quotes: str, policy: str = BYTEKART, said: str = "hi"
) -> list[str]:
    answer = FinalAnswer(language="en", text=text, policy_quotes=list(quotes))
    return check(answer, policy, [MONITOR], [said])


@pytest.mark.parametrize(
    "quote",
    [
        RETURNS,
        RETURNS.removeprefix("- "),
        RETURNS.replace(" ", "  "),
        f"{WARRANTY}\n{RETURNS}",  # they follow each other
    ],
)
def test_a_real_quote(quote: str) -> None:
    assert problems("You have 7 days.", quote) == []


@pytest.mark.parametrize(
    "quote",
    [
        "- Returns: 30 days.",
        RETURNS.replace("sealed box", "any box"),
        "7",  # a part of a line would allow any number in it
        "days",
        "",
        "Updated: 2026-10-10",  # not a rule
        "# ByteKart - Customer Policy",
        f"{RETURNS}\n{ADDRESS}",  # both exist, but not in this order
        DELIVERY,  # another brand's
    ],
)
def test_a_quote_that_is_not_in_the_policy(quote: str) -> None:
    assert problems("Hello", quote)[0].startswith("quote is not in the policy")


@pytest.mark.parametrize(
    "text",
    [
        "It has a 2 year warranty.",
        "It has a two-year warranty.",
        "Two full years.",
        "The warranty is a year.",
        "Warranty ta 2 bochorer.",
        "Warranty ta dui bochor.",
        "ওয়ারেন্টি ২ বছর।",
        "ওয়ারেন্টি দুই বছরের।",
        "দুইবছর",
        "24 months",
        "twenty-four months",
    ],
)
def test_an_invented_duration(text: str) -> None:
    # Also when the customer named it first, and with a real quote beside it
    found = problems(text, WARRANTY, said="is it 2 years? ২ বছর? 24 months?")
    assert found and found[0].startswith("number is not in a quote")


@pytest.mark.parametrize(
    "text",
    [
        "You have 7 days.",
        "You have seven days.",
        "It is a 7-day window.",
        "Apni 7 diner moddhe, ba shat diner moddhe janaben.",
        "আপনি ৭ দিনের মধ্যে জানাবেন।",
        "সাত দিনের মধ্যে।",
        "One of our team can help with both orders.",
        "Eta noy. Din shesh.",  # "noy" is also "not"
        "Your 27-inch monitor is not affected.",  # the name of their item
        "About ORD-2001: you have 7 days.",
    ],
)
def test_numbers_that_are_fine(text: str) -> None:
    assert problems(text, RETURNS) == []


def test_every_number_needs_its_quote() -> None:
    text = "ঢাকায় ২-৩ দিন, বাইরে ৪-৬ দিন।"
    assert problems(text, DELIVERY, policy=GREENLEAF) == []
    assert problems(text, policy=GREENLEAF) == ["number is not in a quote: 2, 3, 4, 6"]


def test_an_order_id() -> None:
    assert problems("Do you mean ORD-2001?") == []
    assert problems("Do you mean ord ২০০১?") == []
    strange = ["not this customer's order: ORD-1002"]
    assert problems("Do you mean ORD-1002?") == strange
    # They wrote it themselves. This tells them nothing new
    assert problems("I can't find ORD-1002.", said="ord 1002 kothay?") == []


def test_all_problems_are_reported() -> None:
    assert len(problems("ORD-1002: 5 days", "- Returns: 5 days.")) == 2


def test_the_known_gap() -> None:
    """The number is right and the unit is wrong. Written down here, so that nobody
    believes it is covered."""
    assert problems("You have 7 years.", RETURNS) == []


def test_an_answer_without_text() -> None:
    assert problems("") == []


def test_the_answers_of_the_fake_model_pass() -> None:
    aurora = (
        "- Returns: within 3 days of delivery for sale items and 10 days for all"
        " others, unworn, with tags."
    )
    every_line = f"{BYTEKART}\n{GREENLEAF}\n{aurora}"
    for messages, script in SCRIPTS.items():
        for tool, arguments in script:
            if tool == FINAL_ANSWER:
                answer = FinalAnswer.model_validate(arguments)
                assert check(answer, every_line, [MONITOR], messages) == [], messages


# Is the model's text worth sending, when our team has the request?

WAITS = {"result": "needs_approval", "refund": {"state": "needs_approval"}}
PROMISE = "Tara apnar sathe jogajog korbe."


def left_out(text: str, result: dict[str, Any], *quotes: str) -> bool:
    answer = FinalAnswer(language="banglish", text=text, policy_quotes=list(quotes))
    return adds_nothing(answer, [{"tool": "any", "result": result}])


@pytest.mark.parametrize(
    "result",
    [
        WAITS,
        {"result": "handed_over"},
        {"result": "needs_human"},
        {"result": "cancelled", "refund": {"state": "needs_approval"}},
    ],
)
def test_code_has_said_it_when_our_team_has_the_request(result: dict[str, Any]) -> None:
    assert left_out(PROMISE, result)
    assert not left_out("5 din er moddhe.", result, RETURNS)
    assert not left_out("Kon order ta?", result)


@pytest.mark.parametrize(
    "result",
    [
        {"result": "refused", "why": "nothing_paid"},
        {"result": "cancelled", "refund": {"state": "approved"}},
        {"result": "cancelled", "refund": None},
        {"result": "orders", "orders": []},
        {"result": "waiting"},
    ],
)
def test_otherwise_the_text_stays(result: dict[str, Any]) -> None:
    assert not left_out("Ar kichu lagle janaben.", result)
