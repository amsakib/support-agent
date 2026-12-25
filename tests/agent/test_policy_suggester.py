"""The model may only suggest, and only what a person can find in the text."""

from typing import Any

import pytest
from test_openrouter import KEY, FakeOpenRouter, calls, message, openrouter  # noqa: F401

from support_agent.agent.models import MAIN_MODEL
from support_agent.agent.policy_suggester import (
    PolicySuggester,
    Suggestion,
    SuggestionFailed,
    create_suggester,
)
from support_agent.config import Settings
from support_agent.policies.store import SEED

POLICY = (SEED / "bytekart-1.md").read_text(encoding="utf-8")
CANCEL = (
    "- Cancellation: allowed until the order is shipped. After shipping, refuse"
    " delivery or request a return."
)
ADDRESS = "- Address change: only before shipping."
FOUND: dict[str, Any] = {
    "cancel_until": "shipped",
    "cancel_payment": "any",
    "cancel_lines": [CANCEL],
    "address_until": "shipped",
    "address_lines": [ADDRESS],
}


def ask(server: FakeOpenRouter, answer: tuple[int, bytes] | None) -> Suggestion:
    server.script = [answer]
    return PolicySuggester(KEY, url=server.url, timeout=0.5).suggest(POLICY)


def test_settings_with_the_lines_they_come_from(openrouter: FakeOpenRouter) -> None:  # noqa: F811
    found = ask(openrouter, calls(("report_settings", FOUND)))
    assert (found.cancel_until, found.cancel_payment) == ("shipped", "any")
    assert found.address_until == "shipped"
    assert (found.cancel_lines, found.address_lines) == ((CANCEL,), (ADDRESS,))
    assert (found.model, found.cost_usd) == (MAIN_MODEL, 0.00032)
    [request] = openrouter.requests
    # The policy is not part of our instructions
    assert [one["role"] for one in request["messages"]] == ["system", "user"]
    assert request["messages"][1]["content"] == POLICY
    assert request["provider"]["data_collection"] == "deny"


@pytest.mark.parametrize(
    "change",
    [
        {"cancel_lines": []},
        {"cancel_lines": ["Cancellation: always allowed."]},  # not in the text
        {"cancel_lines": ["shipped"]},  # a part of a line
        {"cancel_payment": None},
        {"cancel_until": None},
    ],
)
def test_a_cancellation_rule_is_whole_and_proven_or_not_there(
    openrouter: FakeOpenRouter,  # noqa: F811
    change: dict[str, Any],
) -> None:
    found = ask(openrouter, calls(("report_settings", FOUND | change)))
    assert (found.cancel_until, found.cancel_payment) == (None, None)
    assert found.cancel_lines == ()
    assert found.address_until == "shipped"


def test_an_invented_line_is_left_out(openrouter: FakeOpenRouter) -> None:  # noqa: F811
    lines = {"address_lines": ["- Address change: any time.", ADDRESS]}
    found = ask(openrouter, calls(("report_settings", FOUND | lines)))
    assert found.address_lines == (ADDRESS,)


@pytest.mark.parametrize(
    "answer",
    [
        None,  # never answers
        (500, b"{}"),
        message(content="Shipped, I think."),
        calls(("report_settings", FOUND | {"cancel_until": "placed"})),
        calls(("report_settings", FOUND | {"refund_limit": 9000})),
        calls(("report_settings", "not json")),
    ],
)
def test_no_usable_answer_is_no_suggestion(
    openrouter: FakeOpenRouter,  # noqa: F811
    answer: tuple[int, bytes] | None,
) -> None:
    with pytest.raises(SuggestionFailed):
        ask(openrouter, answer)


def test_without_a_real_model_there_is_no_suggester() -> None:
    assert create_suggester(Settings("x", "x")) is None
    fake = Settings("x", "x", openrouter_api_key=KEY, fake_model=True)
    assert create_suggester(fake) is None
    assert create_suggester(Settings("x", "x", openrouter_api_key=KEY)) is not None
