import re
from string import Formatter
from typing import Any

import pytest

from support_agent.messages.replies import (
    LANGUAGES,
    TEXTS,
    build_reply,
    guess_language,
    text,
)

ORDER = {"order_id": "ORD-1005", "item": "Power bank", "status": "placed"}
CHOICE = ORDER | {"order_date": "2026-12-05"}


def step(tool: str, result: str, **more: Any) -> dict[str, Any]:
    return {"tool": tool, "result": {"result": result} | ORDER | more}


def refund(state: str, photo: bool = False) -> dict[str, Any]:
    return {"state": state, "amount_bdt": 1600, "photo_required": photo}


def fields(template: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(template) if name}


@pytest.mark.parametrize("key", TEXTS)
def test_every_text_has_three_languages_with_the_same_values(key: str) -> None:
    assert tuple(TEXTS[key]) == LANGUAGES
    bangla, english, banglish = TEXTS[key].values()
    assert fields(bangla) == fields(english) == fields(banglish)
    assert re.search(r"[\u0980-\u09ff]", bangla)
    assert (english + banglish).isascii()
    assert not re.search(r"[A-Za-z]", Formatter().vformat(bangla, (), _Empty()))


class _Empty(dict):
    def __missing__(self, _: str) -> str:
        return ""


# Every result that a tool can return
RESULTS = [
    step("cancel_order", "cancelled"),
    step("cancel_order", "cancelled", refund=refund("approved")),
    step("cancel_order", "cancelled", refund=refund("needs_approval")),
    step("cancel_order", "cancelled", refund=refund("rejected")),
    step("cancel_order", "already_cancelled"),
    step("cancel_order", "already_cancelled", refund=refund("paid")),
    step("cancel_order", "needs_human", why="x"),
    *(
        step(tool, "refused", why="too_late", status=status)
        for tool in ("cancel_order", "change_address")
        for status in ("packed", "shipped", "delivered")
    ),
    step("change_address", "changed", new_address="House 7"),
    step("change_address", "waiting"),
    step("request_refund", "refused", why="nothing_paid"),
    *(
        step("request_refund", state, refund=refund(state, photo=True))
        for state in (
            *("needs_approval", "approved", "sending", "paid"),
            *("rejected", "unresolved", "settled"),
        )
    ),
    {"tool": "cancel_order", "result": {"result": "not_found", "order_id": "ORD-9"}},
    {"tool": "cancel_order", "result": {"result": "ask_which", "orders": [CHOICE]}},
    {"tool": "handover_to_human", "result": {"result": "handed_over"}},
    {"tool": "cancel_order", "result": {"result": "gave_up_waiting"} | ORDER},
]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("one", RESULTS, ids=lambda s: s["result"]["result"])
def test_every_result_has_a_reply(language: str, one: dict[str, Any]) -> None:
    assert build_reply(language, [one])


@pytest.mark.parametrize("state", ["needs_approval", "approved", "sending"])
def test_nothing_is_called_refunded_before_it_is_paid(state: str) -> None:
    for tool in ("cancel_order", "request_refund"):
        outcome = "cancelled" if tool == "cancel_order" else state
        reply = build_reply("en", [step(tool, outcome, refund=refund(state))])
        assert "refunded" not in reply
        assert "1,600" in reply
    paid = step("request_refund", "paid", refund=refund("paid"))
    assert "has been refunded" in build_reply("en", [paid])


def test_a_refusal_says_why_and_offers_a_person() -> None:
    refused = step("cancel_order", "refused", why="too_late", status="shipped")
    reply = build_reply("en", [refused])
    assert "already been shipped" in reply
    assert "talk to a person" in reply


def test_the_photo_is_mentioned_only_when_it_is_needed() -> None:
    for photo in (True, False):
        one = step(
            "request_refund", "needs_approval", refund=refund("needs_approval", photo)
        )
        assert ("photo" in build_reply("en", [one])) is photo


def test_results_come_before_the_words_of_the_model() -> None:
    reply = build_reply("en", [step("cancel_order", "cancelled")], answer="Thanks!")
    assert reply.splitlines() == [
        "ORD-1005 (Power bank): your order is now cancelled.",
        "Thanks!",
    ]


def test_an_echo_and_an_answered_question_are_left_out() -> None:
    asked = {"tool": "cancel_order", "result": {"result": "ask_which", "orders": []}}
    reply = build_reply(
        "en",
        [
            asked,
            {"tool": "cancel_order", "result": {"result": "invalid", "problem": "x"}},
            step("cancel_order", "cancelled"),
            step("cancel_order", "already_cancelled"),
        ],
    )
    assert reply == "ORD-1005 (Power bank): your order is now cancelled."


def test_shown_orders_with_their_refund_and_one_that_is_not_found() -> None:
    order = ORDER | {"status": "cancelled", "refund": refund("sending")}
    reply = build_reply("en", [], [order, {"result": "not_found"}])
    assert reply.splitlines() == [
        "ORD-1005 (Power bank): this order is cancelled.",
        text(
            "en", "refund.approved", order="ORD-1005 (Power bank)", amount="BDT 1,600"
        ),
        text("en", "not_found"),
    ]


def test_an_address_with_braces_is_only_text() -> None:
    one = step("change_address", "changed", new_address="{order} {0}")
    assert "{order} {0}" in build_reply("en", [one])


def test_amounts_in_bangla() -> None:
    one = step("cancel_order", "cancelled", refund=refund("approved"))
    assert "১,৬০০ টাকা" in build_reply("bn", [one])


@pytest.mark.parametrize(
    ("message", "language"),
    [
        ("আমার মধুর অর্ডারটা কবে আসবে?", "bn"),
        ("Amar saree ta te ekta chhera ache, taka ferot chai. ORD-2001", "banglish"),
        ("kurti ta return korbo, koto din er moddhe korte hobe?", "banglish"),
        ("ORD-2001 er status ki?", "banglish"),
        ("Do you give 2 year warranty on the monitor?", "en"),
        ("actually don't cancel, just change the address to Banani", "en"),
        ("ORD-2001 বাতিল করুন please", "bn"),
        ("", "en"),
    ],
)
def test_guess_language(message: str, language: str) -> None:
    assert guess_language(message) == language


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_settled_refund_is_never_called_refunded(language: str) -> None:
    """We sent nothing, so we do not say that we did. A person can say more."""
    settled = refund("settled")
    replies = [
        build_reply(language, [step("request_refund", "settled", refund=settled)]),
        build_reply(
            language, [step("cancel_order", "already_cancelled", refund=settled)]
        ),
        build_reply(language, [], [ORDER | {"refund": settled}]),
    ]
    handled, offer = TEXTS["refund.settled"][language], TEXTS["offer_person"][language]
    paid = TEXTS["refund.paid"][language]
    for reply in replies:
        assert handled.split("{order}")[1] in reply
        assert offer in reply
        assert paid.split("{amount}")[-1] not in reply
