"""What the agent loop needs from a language model.

`ChatModel` is the one interface in this project, because the real model and the fake
one must be interchangeable. The model only answers "what next?". It never calls a
tool itself.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import openai
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from support_agent.agent.tools import TOOLS
from support_agent.config import Settings

FINAL_ANSWER = "final_answer"

OPENROUTER_URL = "https://openrouter.ai/api/v1"

# Provisional, until the model test has chosen
MAIN_MODEL = "anthropic/claude-haiku-5.5"
MODEL_TIMEOUT_SECONDS = 20

# A long answer in Bangla needs about 1,000. The limit stops a model that never ends
MAX_TOKENS = 2000

# The name of the file is saved with every call. To change the prompt, add a new file
PROMPT_VERSION = "agent_v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text(
    encoding="utf-8"
)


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


class OpenRouterModel:
    """A real model. OpenRouter offers the models of many makers behind one address, in
    OpenAI's format, so LangChain's client for OpenAI works for all of them."""

    prompt_version = PROMPT_VERSION

    def __init__(
        self,
        name: str,
        api_key: str,
        *,
        timeout: float,
        url: str = OPENROUTER_URL,
        data_collection: Literal["deny", "allow"] = "deny",
    ) -> None:
        """`allow` lets companies keep and train on what we send. Most free models ask
        for that. Only for tests with invented messages, never for customers."""
        self.name = name
        self._client = ChatOpenAI(
            model=name,
            api_key=api_key,
            base_url=url,
            timeout=timeout,
            max_retries=0,  # a second try is our decision, not the library's
            max_tokens=MAX_TOKENS,
            use_responses_api=False,  # otherwise the library chooses by model name
            extra_body={
                "reasoning": {"effort": "none"},  # faster and cheaper
                "provider": {"data_collection": data_collection},
            },
        ).bind_tools(_tool_descriptions(), tool_choice="required")

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        try:
            answer = self._client.invoke(_as_messages(conversation))
        except openai.APITimeoutError:
            raise ModelFailed("timeout") from None
        except (openai.OpenAIError, ValueError, KeyError, TypeError) as error:
            # The last three are LangChain's, for an answer that it cannot read.
            # `from None`: the original text can repeat what the customer wrote
            raise ModelFailed("error", _what_went_wrong(error)) from None

        if not answer.tool_calls:
            # Only text, or arguments that are not JSON
            raise ModelFailed("bad_output", "no usable tool call")
        # Not every model can be told to send one call at a time. We take the first. The
        # model sees its result and can then ask for the next one
        call = answer.tool_calls[0]
        if call["name"] == FINAL_ANSWER:
            _check_shape(call["args"])
        usage = answer.response_metadata.get("token_usage") or {}
        return ModelTurn(
            tool=call["name"],
            arguments=call["args"],
            model=self.name,
            prompt_version=self.prompt_version,
            tokens_in=usage.get("prompt_tokens"),
            tokens_out=usage.get("completion_tokens"),
            cost_usd=usage.get("cost"),  # what OpenRouter charged, in USD
        )


def _tool_descriptions() -> list[dict[str, Any]]:
    """The same classes that check the arguments also describe them to the model. What
    each tool is for is in the prompt, so that it has a version."""
    shapes: dict[str, type[BaseModel]] = {name: TOOLS[name][0] for name in TOOLS}
    shapes[FINAL_ANSWER] = FinalAnswer
    return [
        {
            "type": "function",
            "function": {"name": name, "parameters": shape.model_json_schema()},
        }
        for name, shape in shapes.items()
    ]


def _as_messages(conversation: Conversation) -> list[BaseMessage]:
    """Our rules and the policy, then the customer's words, then what was done so far.

    The customer's words are JSON. A quotation mark in them is escaped, so a message
    cannot end its own field and pretend to be something else."""
    customer = {"earlier": conversation.history, "answer_now": conversation.messages}
    messages: list[BaseMessage] = [
        SystemMessage(PROMPT + conversation.policy),
        HumanMessage(json.dumps(customer, ensure_ascii=False)),
    ]
    for number, step in enumerate(conversation.steps):
        call_id = f"step_{number}"
        call = {"name": step["tool"], "args": step["arguments"], "id": call_id}
        result = json.dumps(step["result"], ensure_ascii=False)
        messages.append(AIMessage("", tool_calls=[call]))
        messages.append(ToolMessage(result, tool_call_id=call_id))
    return messages


def _check_shape(arguments: Any) -> None:
    try:
        FinalAnswer.model_validate(arguments)
    except ValidationError as error:
        problems = f"{error.error_count()} problems in the final answer"
        raise ModelFailed("bad_output", problems) from None


def _what_went_wrong(error: Exception) -> str:
    """For the log: the kind of error, and the HTTP status when there is one."""
    status = getattr(error, "status_code", None)
    if status is None and error.args and isinstance(error.args[0], dict):
        status = error.args[0].get("code")  # OpenRouter can send an error with a 200
    return f"{type(error).__name__} {status or ''}".strip()


def create_model(settings: Settings) -> ChatModel:
    """The fake model only runs when it is asked for: a server without a key must stop,
    not pretend to be an agent."""
    if settings.fake_model:
        from support_agent.agent.fake_model import FakeModel

        return FakeModel()
    if not settings.openrouter_api_key:
        raise RuntimeError(
            "No model. Set OPENROUTER_API_KEY, or FAKE_MODEL=1 to run with scripted"
            " answers. See .env.example"
        )
    return OpenRouterModel(
        MAIN_MODEL, settings.openrouter_api_key, timeout=MODEL_TIMEOUT_SECONDS
    )
