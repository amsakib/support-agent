"""The four conditions of the load test, each with a result that breaks it."""

from typing import Any

import pytest
from load_test import TO_APPROVE, conditions, messages_for

GOOD: dict[str, Any] = {
    "codes": {"200": 100, "303": 1, "409": 1},
    "requests": 50,
    "events": 42,
    "events_stored": 42,
    "events_answered": 42,
    "cancelled_twice": 0,
    "refunds": {"paid": 9},
    "paid_orders": 9,
    "paid_twice": [],
    "paid_not_wanted": [],
    "approvals": [303, 409],
    "second_was_told": True,
}


def test_a_good_result_passes() -> None:
    assert [good for _, good, _ in conditions(GOOD)] == [True] * 4
    # An answer that got lost eight times: a person looks at it. Nothing was paid twice
    lost = GOOD | {"refunds": {"paid": 8, "unresolved": 1}}
    assert all(good for _, good, _ in conditions(lost))


@pytest.mark.parametrize(
    ("condition", "change"),
    [
        (0, {"codes": {"200": 100, "500": 1}}),
        (0, {"codes": {"200": 100, "503": 1}}),
        (1, {"events_stored": 43}),
        (1, {"events_answered": 41}),
        (1, {"cancelled_twice": 1}),
        (2, {"paid_twice": ["bytekart ORD-8001"]}),
        (2, {"paid_not_wanted": ["aurora ORD-8001"]}),
        (2, {"paid_orders": 8}),  # we say paid, the provider does not
        (2, {"refunds": {"paid": 8, "sending": 1}}),
        (3, {"approvals": [303, 303]}),
        (3, {"approvals": [409, 409]}),
        (3, {"second_was_told": False}),
    ],
)
def test_each_condition_can_fail(condition: int, change: dict[str, Any]) -> None:
    result = [good for _, good, _ in conditions(GOOD | change)]
    assert result == [place != condition for place in range(4)]


@pytest.mark.parametrize(("model", "requests"), [("fake", 50), ("real", 10)])
def test_the_messages_are_new_duplicate_and_out_of_order(
    model: str, requests: int
) -> None:
    messages = messages_for(model)
    assert sum(message.copies for message in messages) == requests
    assert any(message.copies > 1 for message in messages)
    assert any(message.after for message in messages)
    # The customer of the approved refund is quiet. A new message would stop it
    assert TO_APPROVE.phone not in {message.order.phone for message in messages}
