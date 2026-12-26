"""What the agent loop needs from a language model.

`ChatModel` is the one interface in this project, because the real model and the fake
one must be interchangeable. The model only answers "what next?". It never calls a
tool itself.

The loop does not ask a model directly. It asks `FallbackModel`, which has others for
when the first fails, and which keeps the time.
"""

import contextvars
import json
import logging
import threading
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, replace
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

log = logging.getLogger(__name__)

type Outcome = Literal["ok", "timeout", "error", "bad_output"]

FINAL_ANSWER = "final_answer"

OPENROUTER_URL = "https://openrouter.ai/api/v1"

# Chosen by test, see reports/model-test.md. From two makers, so that one problem does not
# stop both. They are not settings: going back to an old image also brings back its model
MAIN_MODEL = "deepseek/deepseek-v4.1-flash-1214"
FALLBACK_MODEL = "openai/gpt-6-luna"

# About 70 hosts run this open model, with different precision, speed and price. We name
# three, in this order. The test ran on the first one only, the others are for its outages.
# "spot" is spare capacity that can be slow, and a plain "fireworks" would include it
PROVIDERS: dict[str, dict[str, Any]] = {
    "deepseek/deepseek-v4.1-flash-1214": {
        "order": ["fireworks", "deepinfra/fp8", "together"],
        "allow_fallbacks": False,  # no host outside this list
        "ignore": ["fireworks/spot", "fireworks/us/spot", "together/spot"],
    }
}

# A long answer in Bangla needs about 1,000. The limit stops a model that never ends
MAX_TOKENS = 2000

# The name of the file is saved with every call. To change the prompt, add a new file.
# The descriptions of the tools count too: v3 is the text of v2, with descriptions
PROMPT_VERSION = "agent_v4"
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
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    answer_id: str | None = None  # OpenRouter knows by it which host answered


class ModelFailed(Exception):
    """No usable answer. An answer that we cannot use still costs money."""

    def __init__(
        self,
        outcome: Literal["timeout", "error", "bad_output"],
        detail: str = "",
        *,
        cost_usd: float | None = None,
    ) -> None:
        super().__init__(f"{outcome} {detail}".strip())
        self.outcome = outcome
        self.cost_usd = cost_usd


class ChatModel(Protocol):
    name: str
    prompt_version: str

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        """Raises ModelFailed."""
        ...


class FinalAnswer(BaseModel):
    """End your work and reply to the customer. It changes nothing."""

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


def open_client(
    name: str,
    api_key: str,
    *,
    timeout: float,
    url: str = OPENROUTER_URL,
    data_collection: Literal["deny", "allow"] = "deny",
    reasoning: Literal["none", "low"] = "none",
) -> ChatOpenAI:
    """`allow` lets companies keep and train on what we send. Most free models ask for
    that. Only for tests with invented messages, never for customers."""
    body: dict[str, Any] = {
        "reasoning": {"effort": reasoning},  # "none" is faster and cheaper
        "provider": {"data_collection": data_collection} | PROVIDERS.get(name, {}),
    }
    if name in PROVIDERS:
        body["service_tier"] = "default"  # not "flex", which is cheap and waits
    return ChatOpenAI(
        model=name,
        api_key=api_key,
        base_url=url,
        timeout=timeout,
        max_retries=0,  # a second try is our decision, not the library's
        max_tokens=MAX_TOKENS,
        use_responses_api=False,  # otherwise the library chooses by model name
        extra_body=body,
    )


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
        reasoning: Literal["none", "low"] = "none",
    ) -> None:
        self.name = name
        self._client = open_client(
            name,
            api_key,
            timeout=timeout,
            url=url,
            data_collection=data_collection,
            reasoning=reasoning,
        ).bind_tools(_tool_descriptions(), tool_choice="required")

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        try:
            answer = self._client.invoke(_as_messages(conversation))
        except openai.APITimeoutError:
            raise ModelFailed("timeout") from None
        except (openai.OpenAIError, ValueError, KeyError, TypeError) as error:
            # The last three are LangChain's, for an answer that it cannot read.
            # `from None`: the original text can repeat what the customer wrote
            raise ModelFailed("error", what_went_wrong(error)) from None

        usage = answer.response_metadata.get("token_usage") or {}
        cost = usage.get("cost")  # what OpenRouter charged, in USD
        if not answer.tool_calls:
            # Only text, or arguments that are not JSON
            raise ModelFailed("bad_output", "no usable tool call", cost_usd=cost)
        # Not every model can be told to send one call at a time. We take the first. The
        # model sees its result and can then ask for the next one
        call = answer.tool_calls[0]
        return ModelTurn(
            tool=call["name"],
            arguments=call["args"],
            model=self.name,
            prompt_version=self.prompt_version,
            tokens_in=usage.get("prompt_tokens"),
            tokens_out=usage.get("completion_tokens"),
            cost_usd=cost,
            answer_id=answer.response_metadata.get("id"),
        )


def _tool_descriptions() -> list[dict[str, Any]]:
    """The same classes that check the arguments also describe the tools to the model.
    The docstring says what a tool is for. The prompt has the detailed rules."""
    shapes: dict[str, type[BaseModel]] = {name: TOOLS[name][0] for name in TOOLS}
    shapes[FINAL_ANSWER] = FinalAnswer
    return [describe_tool(name, shape) for name, shape in shapes.items()]


def describe_tool(name: str, shape: type[BaseModel]) -> dict[str, Any]:
    parameters = shape.model_json_schema()
    # Pydantic puts the docstring here. A class without one stops the start
    description = parameters.pop("description")
    function = {"name": name, "description": description, "parameters": parameters}
    return {"type": "function", "function": function}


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


def wrong_shape(arguments: Any) -> str | None:
    """What is wrong with the arguments of `final_answer`, if anything. Then the next
    model is asked."""
    try:
        FinalAnswer.model_validate(arguments)
    except ValidationError as error:
        return f"{error.error_count()} problems in the final answer"
    if strange := foreign_letters(arguments["language"], arguments.get("text", "")):
        return f"letters of another alphabet: {', '.join(sorted(strange))}"
    return None


def foreign_letters(language: str, text: str) -> set[str]:
    """Models sometimes put a Hindi or a Russian letter into a Bangla word. A customer
    cannot read that. Latin letters are fine in Bangla: "Honey 500g" is a name."""
    allowed = ("LATIN", "BENGALI") if language == "bn" else ("LATIN",)
    return {
        letter
        for letter in text
        if letter.isalpha() and not unicodedata.name(letter, "").startswith(allowed)
    }


def what_went_wrong(error: Exception) -> str:
    """For the log: the kind of error, and the HTTP status when there is one."""
    status = getattr(error, "status_code", None)
    if status is None and error.args and isinstance(error.args[0], dict):
        status = error.args[0].get("code")  # OpenRouter can send an error with a 200
    return f"{type(error).__name__} {status or ''}".strip()


@dataclass(frozen=True)
class ModelCall:
    """One question to one model, for the table `model_calls`."""

    model: str
    prompt_version: str
    is_fallback: bool
    outcome: Outcome
    latency_ms: int
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None  # unknown after a timeout, although we may pay for it


@dataclass(frozen=True)
class Asked:
    turn: ModelTurn | None  # None: no model could answer
    calls: list[ModelCall]  # every try. The last one gave the turn
    failed: str | None = None  # why there is no turn


class FallbackModel:
    """Asks the first model. If it fails, is too slow, or answers with something that we
    cannot use, asks the next one the same question. The conversation holds the finished
    steps, so the next one continues and does not begin again."""

    def __init__(self, *models: ChatModel, timeout: float = 8) -> None:
        self.models = models
        self._timeout = timeout  # for each call

    def ask(self, conversation: Conversation, ends_at: float) -> Asked:
        """`ends_at` is when the whole run must stop, on the clock of time.monotonic().
        Never raises: whatever goes wrong in there, the customer still gets a reply."""
        calls: list[ModelCall] = []
        for model in self.models:
            started = time.monotonic()
            seconds = min(self._timeout, ends_at - started)
            if seconds <= 0:
                return Asked(None, calls, "out of time")
            turn, outcome, cost = _try(model, conversation, seconds)
            calls.append(
                ModelCall(
                    model=model.name,
                    prompt_version=model.prompt_version,
                    is_fallback=model is not self.models[0],
                    outcome=outcome,
                    latency_ms=round((time.monotonic() - started) * 1000),
                    tokens_in=turn.tokens_in if turn else None,
                    tokens_out=turn.tokens_out if turn else None,
                    cost_usd=cost,
                )
            )
            if outcome == "ok":
                return Asked(turn, calls)
        return Asked(None, calls, "no model could answer")


def _try(
    model: ChatModel, conversation: Conversation, seconds: float
) -> tuple[ModelTurn | None, Outcome, float | None]:
    """The turn, how it went, and the cost."""
    try:
        turn = _in_time(seconds, lambda: model.next_turn(conversation))
    except TimeoutError:
        log.warning("%s: no answer after %.1f seconds", model.name, seconds)
        return None, "timeout", None
    except ModelFailed as error:
        log.warning("%s failed: %s", model.name, error)
        return None, error.outcome, error.cost_usd
    except Exception:
        log.exception("%s failed", model.name)
        return None, "error", None

    turn = replace(turn, tool=clean(turn.tool), arguments=clean(turn.arguments))
    if turn.tool == FINAL_ANSWER and (problem := wrong_shape(turn.arguments)):
        log.warning("%s: %s", model.name, problem)
        return turn, "bad_output", turn.cost_usd
    return turn, "ok", turn.cost_usd


def _in_time[T](seconds: float, work: Callable[[], T]) -> T:
    """Do this in a thread of its own and wait at most so long. Then: TimeoutError.

    The timeout of an HTTP client is not enough. It counts the wait between two pieces
    of data, so an answer that drips in slowly never reaches it.

    Python cannot stop a thread, so a late call goes on and nobody reads its answer.
    That is safe only because a model answers and never acts. Do not use this for a
    payment. A daemon thread does not keep a stopping process alive."""
    result: Future[T] = Future()
    # LangChain finds the current trace in a context variable. A new thread has none
    context = contextvars.copy_context()

    def run() -> None:
        try:
            result.set_result(context.run(work))
        except Exception as error:  # noqa: BLE001 - raised again by result()
            result.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    return result.result(timeout=seconds)


def create_model(settings: Settings) -> FallbackModel:
    """The fake model only runs when it is asked for: a server without a key must stop,
    not pretend to be an agent."""
    # Imported here, because both of them import this file
    from support_agent.agent.fake_model import FakeModel
    from support_agent.agent.rules_only import RulesOnlyModel

    if settings.fake_model:
        return FallbackModel(FakeModel(), timeout=settings.model_timeout_seconds)
    if not settings.openrouter_api_key:
        raise RuntimeError(
            "No model. Set OPENROUTER_API_KEY, or FAKE_MODEL=1 to run with scripted"
            " answers. See .env.example"
        )
    seconds = settings.model_timeout_seconds
    key = settings.openrouter_api_key
    # Without thinking first, it left out the number of days, or promised an approval
    main = OpenRouterModel(MAIN_MODEL, key, timeout=seconds, reasoning="low")
    fallback = OpenRouterModel(FALLBACK_MODEL, key, timeout=seconds)
    return FallbackModel(main, fallback, RulesOnlyModel(), timeout=seconds)
