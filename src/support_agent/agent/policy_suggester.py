"""Reads a policy text and suggests its settings. A person decides.

One call to a model, which can choose only from the values that the rules know. It must
also name the lines it used. A suggestion without a line that is really in the text is
dropped: a person should never have to trust the model's word alone.
"""

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import openai
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from support_agent.agent.answer_checks import is_quoted_from
from support_agent.agent.models import (
    MAIN_MODEL,
    OPENROUTER_URL,
    clean,
    describe_tool,
    open_client,
    what_went_wrong,
)
from support_agent.config import Settings

log = logging.getLogger(__name__)

SECONDS = 20  # a person waits for it, not a customer
PROMPT_VERSION = "policy_suggester_v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text(
    encoding="utf-8"
)

type Step = Literal["packed", "shipped", "delivered"]


class FoundSettings(BaseModel):
    """Report the settings that the policy states."""

    model_config = ConfigDict(extra="forbid")

    cancel_until: Step | None = None
    cancel_payment: Literal["any", "COD"] | None = None
    cancel_lines: list[str] = Field(default_factory=list, max_length=10)
    address_until: Step | None = None
    address_lines: list[str] = Field(default_factory=list, max_length=10)


@dataclass(frozen=True)
class Suggestion:
    """An empty setting: the model found nothing that a person could check."""

    cancel_until: str | None = None
    cancel_payment: str | None = None
    cancel_lines: tuple[str, ...] = ()
    address_until: str | None = None
    address_lines: tuple[str, ...] = ()
    model: str = ""
    cost_usd: float | None = None
    latency_ms: int = 0


class SuggestionFailed(Exception):
    """No suggestion. The form works without one."""


class Suggester(Protocol):
    def suggest(self, policy: str) -> Suggestion:
        """Raises SuggestionFailed."""
        ...


class PolicySuggester:
    def __init__(
        self, api_key: str, *, url: str = OPENROUTER_URL, timeout: float = SECONDS
    ) -> None:
        self._client = open_client(
            MAIN_MODEL, api_key, timeout=timeout, url=url, reasoning="low"
        ).bind_tools(
            [describe_tool("report_settings", FoundSettings)], tool_choice="required"
        )

    def suggest(self, policy: str) -> Suggestion:
        started = time.monotonic()
        try:
            answer = self._client.invoke([SystemMessage(PROMPT), HumanMessage(policy)])
            found = FoundSettings.model_validate(clean(answer.tool_calls[0]["args"]))
        except ValidationError as error:
            raise SuggestionFailed(f"{error.error_count()} wrong values") from None
        except (openai.OpenAIError, LookupError, ValueError, TypeError) as error:
            raise SuggestionFailed(what_went_wrong(error)) from None
        usage = answer.response_metadata.get("token_usage") or {}
        return checked(
            policy,
            found,
            cost_usd=usage.get("cost"),
            latency_ms=round((time.monotonic() - started) * 1000),
        )


def checked(
    policy: str,
    found: FoundSettings,
    *,
    cost_usd: float | None = None,
    latency_ms: int = 0,
) -> Suggestion:
    """Only what a person can compare with the text. The cancellation limit and its way
    of paying are one rule, so there are both or none."""
    cancel = tuple(one for one in found.cancel_lines if is_quoted_from(policy, one))
    address = tuple(one for one in found.address_lines if is_quoted_from(policy, one))
    has_cancel = bool(cancel and found.cancel_until and found.cancel_payment)
    has_address = bool(address and found.address_until)
    return Suggestion(
        cancel_until=found.cancel_until if has_cancel else None,
        cancel_payment=found.cancel_payment if has_cancel else None,
        cancel_lines=cancel if has_cancel else (),
        address_until=found.address_until if has_address else None,
        address_lines=address if has_address else (),
        model=MAIN_MODEL,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
    )


def create_suggester(settings: Settings) -> Suggester | None:
    """None without a real model: then a person fills in the form alone."""
    if settings.fake_model or not settings.openrouter_api_key:
        return None
    return PolicySuggester(settings.openrouter_api_key)
