"""What the agent loop needs from a language model.

`ChatModel` is the one interface in this project, because the real model and the fake
one must be interchangeable. The model only answers "what next?". It never calls a
tool itself.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from support_agent.config import Settings

FINAL_ANSWER = "final_answer"


@dataclass(frozen=True)
class Conversation:
    """Everything the model may see. Not in here: the phone number."""

    policy: str  # the text of the version in effect
    history: list[dict[str, str]]  # earlier messages with our replies
    messages: list[str]  # what this run has to answer, in order
    steps: list[dict[str, Any]]  # tool calls of this run, with their results


@dataclass(frozen=True)
class ModelTurn:
    """One answer of a model: a tool and its arguments. To end the loop it "calls"
    `final_answer`."""

    tool: str
    arguments: Any
    model: str
    prompt_version: str
    is_fallback: bool = False
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None


class ModelFailed(Exception):
    """No usable answer."""

    def __init__(
        self, outcome: Literal["timeout", "error", "bad_output"], detail: str = ""
    ) -> None:
        super().__init__(f"{outcome} {detail}".strip())
        self.outcome = outcome


class ChatModel(Protocol):
    name: str
    prompt_version: str

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        """Raises ModelFailed."""
        ...


class FinalAnswer(BaseModel):
    """The end of the loop. It changes nothing."""

    model_config = ConfigDict(extra="forbid")

    language: Literal["bn", "en", "banglish"]
    text: str = Field("", max_length=2000)
    policy_quotes: list[str] = Field(default_factory=list, max_length=10)
    show_orders: list[str] = Field(default_factory=list, max_length=10)


def clean(value: Any) -> Any:
    """Remove what Postgres cannot store from a model's answer: the zero character and
    halves of characters."""
    match value:
        case str():
            text = value.replace("\x00", "")
            return text.encode("utf-8", "replace").decode("utf-8")
        case list():
            return [clean(one) for one in value]
        case dict():
            return {clean(str(name)): clean(one) for name, one in value.items()}
        case _:
            return value


def create_model(settings: Settings) -> ChatModel:
    """The real models come in phase 4. The fake one only runs when it is asked for:
    a server without a key must stop, not pretend to be an agent."""
    if not settings.fake_model:
        raise RuntimeError(
            "No model. Set FAKE_MODEL=1 to run with scripted answers. See .env.example"
        )
    from support_agent.agent.fake_model import FakeModel

    return FakeModel()
