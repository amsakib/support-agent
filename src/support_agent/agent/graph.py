"""The agent loop: model -> tool -> model -> ... -> finish.

LangGraph saves the state after every node and before the next one starts. It only
remembers where the agent was. What happened to orders and money is in our own tables.

After a crash a node starts again from its beginning. So a tool call returns its saved
result, and `finish` does all of its work in one transaction.
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, TypedDict

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import ValidationError

from support_agent import audit
from support_agent.agent.models import (
    FINAL_ANSWER,
    ChatModel,
    Conversation,
    FinalAnswer,
    ModelFailed,
    ModelTurn,
    clean,
)
from support_agent.agent.order_choice import mentioned_order_ids
from support_agent.agent.runs import (
    LeaseLost,
    RunContext,
    release_lease,
    renew_lease,
    still_holds,
)
from support_agent.agent.tools import execute, order_facts
from support_agent.agent.tracing import create_tracers
from support_agent.config import Settings
from support_agent.db.pool import limit_to_brand
from support_agent.messages.handovers import hand_over
from support_agent.messages.intake import read_event, recent_exchanges
from support_agent.messages.ordering import held_messages, settle
from support_agent.messages.replies import build_reply, guess_language
from support_agent.orders.store import find_order

log = logging.getLogger(__name__)

MAX_MODEL_CALLS = 4
MAX_ATTEMPTS = 5  # to finish one run. Then a person gets the message


class RunState(TypedDict):
    """Saved after every node, so only plain values. The phone number and the policy
    are not in it: they are in RunContext, which is not saved."""

    events: list[int]  # this run's event, then the messages that waited for it
    messages: list[str]
    history: list[dict[str, str]]
    model_calls: int
    steps: list[dict[str, Any]]  # finished tool calls: tool, arguments, result
    call: dict[str, Any] | None  # the tool call to run next
    answer: dict[str, Any] | None  # the model's final answer
    failed: str | None  # why there is no final answer
    model: str | None  # who answered last, for the audit log
    prompt_version: str | None


type Agent = CompiledStateGraph[RunState, RunContext, RunState, RunState]


def build_graph(
    model: ChatModel,
    checkpointer: PostgresSaver,
    pool: ConnectionPool,
    settings: Settings,
) -> Agent:
    def ask_model(state: RunState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        ctx = runtime.context
        _renew(pool, ctx, settings)
        conversation = Conversation(
            policy=ctx.policy.body,
            history=state["history"],
            messages=state["messages"],
            steps=state["steps"],
        )
        started = time.monotonic()
        # No connection is held here, and no transaction is open
        turn, answer, failed = _ask(model, conversation)
        _save_model_call(pool, ctx, model, turn, failed, started)
        call = None
        if turn is not None and answer is None and failed is None:
            call = {"tool": turn.tool, "arguments": turn.arguments}
        return {
            "model_calls": state["model_calls"] + 1,
            "call": call,
            "answer": answer.model_dump() if answer else None,
            "failed": failed,
            "model": turn.model if turn else model.name,
            "prompt_version": turn.prompt_version if turn else model.prompt_version,
        }

    def run_tool(state: RunState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        _renew(pool, runtime.context, settings)
        call = state["call"]
        assert call is not None
        # The number of finished steps is the same after a restart, so the tool finds
        # its own saved result
        step = len(state["steps"])
        result = execute(pool, runtime.context, step, call["tool"], call["arguments"])
        return {"steps": [*state["steps"], call | {"result": result}], "call": None}

    def finish(state: RunState, runtime: Runtime[RunContext]) -> dict[str, Any]:
        with pool.connection() as conn:
            save_reply(conn, runtime.context, state, settings)
        return {}

    def after_model(state: RunState) -> str:
        return "run_tool" if state["call"] else "finish"

    def after_tool(state: RunState) -> str:
        return "ask_model" if state["model_calls"] < MAX_MODEL_CALLS else "finish"

    graph = StateGraph(RunState, context_schema=RunContext)
    graph.add_node("ask_model", ask_model)
    graph.add_node("run_tool", run_tool)
    graph.add_node("finish", finish)
    graph.add_edge(START, "ask_model")
    graph.add_conditional_edges("ask_model", after_model, ["run_tool", "finish"])
    graph.add_conditional_edges("run_tool", after_tool, ["ask_model", "finish"])
    graph.add_edge("finish", END)
    agent = graph.compile(checkpointer=checkpointer)
    return agent.with_config(callbacks=create_tracers(settings))


def run(
    agent: Agent, pool: ConnectionPool, ctx: RunContext, settings: Settings
) -> None:
    """Start this run, or continue it from its last checkpoint. Afterwards the reply
    is saved and the lease is released."""
    with pool.connection() as conn:
        event = read_event(conn, ctx.run_event)
        messages = [event, *held_messages(conn, event)]
        ids = [one.id for one in messages]
        start = RunState(
            events=ids,
            messages=[one.body for one in messages],
            history=recent_exchanges(conn, event, ids),
            model_calls=0,
            steps=[],
            call=None,
            answer=None,
            failed=None,
            model=None,
            prompt_version=None,
        )
        if ctx.attempt > MAX_ATTEMPTS:
            log.error("event %s: gave up after %s attempts", event.id, MAX_ATTEMPTS)
            state = start | {"steps": _saved_steps(conn, ctx), "failed": "gave up"}
            save_reply(conn, ctx, state, settings)
            return

    config = {
        "configurable": {"thread_id": f"{event.tenant}:{event.event_id}"},
        # For traces: one name for all runs, and how to find this one in Postgres
        "run_name": "message",
        "metadata": {
            "langfuse_tags": [event.tenant],
            "event": event.id,
            "attempt": ctx.attempt,
        },
    }
    # `next` names the node that did not finish. Without one there is no checkpoint:
    # the process died before the first, or this is a new run
    begun = agent.get_state(config).next
    agent.invoke(None if begun else start, config, context=ctx, durability="sync")


def save_reply(
    conn: psycopg.Connection, ctx: RunContext, state: RunState, settings: Settings
) -> None:
    """The end of a run, in one transaction: reply, actions, any handover, the order of
    the messages, and the lease."""
    if not still_holds(conn, ctx):
        raise LeaseLost(ctx)
    limit_to_brand(conn, ctx.tenant)
    answer = FinalAnswer.model_validate(state["answer"]) if state["answer"] else None
    steps = list(state["steps"])
    shown = _shown_orders(conn, ctx, answer.show_orders) if answer else []

    why = None
    if answer is None:
        why = state["failed"] or f"no answer after {MAX_MODEL_CALLS} model calls"
    elif not build_reply(answer.language, steps, shown, answer.text):
        why = "the model's answer was empty"
    if why is not None:
        hand_over(conn, tenant=ctx.tenant, event=ctx.run_event, reason=why)
        steps.append({"tool": "handover_to_human", "result": {"result": "handed_over"}})

    language = (
        answer.language if answer else guess_language(" ".join(state["messages"]))
    )
    reply = build_reply(language, steps, shown, answer.text if answer else "")
    actions = [_action(step) for step in steps if _is_action(step)]
    waiting = any(action["result"] == "waiting" for action in actions)

    conn.execute(
        "update events set state = %(state)s, reply = %(reply)s,"
        " actions = %(actions)s, policy_version = %(version)s,"
        " wait_until = case when %(waiting)s"
        "  then now() + make_interval(secs => %(wait)s) end,"
        # A message that waited keeps the time of its first reply
        " latency_ms = coalesce(latency_ms,"
        "  extract(epoch from clock_timestamp() - received_at) * 1000)"
        " where id = any(%(events)s)",
        {
            "state": "waiting" if waiting else "done",
            "reply": reply,
            "actions": Jsonb(actions),
            "version": ctx.policy.version,
            "waiting": waiting,
            "wait": settings.held_message_seconds,
            "events": state["events"],
        },
    )
    settle(conn, read_event(conn, ctx.run_event))
    audit.record(
        conn,
        tenant=ctx.tenant,
        event=ctx.run_event,
        actor_type="model" if answer else "code",
        actor=(state["model"] or "none") if answer else "finish",
        decision="replied" if why is None else "handed_over",
        inputs={
            "events": state["events"],
            "answer": state["answer"],
            "why": why,
            "actions": actions,
        },
        policy_version=ctx.policy.version,
        model=state["model"],
        prompt_version=state["prompt_version"],
    )
    release_lease(conn, ctx)


@contextmanager
def open_checkpointer(url: str) -> Iterator[PostgresSaver]:
    """LangGraph's own connections. It needs `autocommit`, which our pool must not have.
    Its saver works on one checkpoint at a time, so two connections are enough."""
    with ConnectionPool(
        url,
        min_size=1,
        max_size=2,
        open=True,
        timeout=10,
        check=ConnectionPool.check_connection,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    ) as pool:
        # None: load plain values and nothing else from a checkpoint
        yield PostgresSaver(
            pool, serde=JsonPlusSerializer(allowed_msgpack_modules=None)
        )


def _ask(
    model: ChatModel, conversation: Conversation
) -> tuple[ModelTurn | None, FinalAnswer | None, str | None]:
    """The model's turn, its final answer if this was the last one, or why it failed.
    Whatever goes wrong in there, the customer still gets a reply."""
    try:
        turn = model.next_turn(conversation)
    except ModelFailed as error:
        log.warning("model failed: %s", error)
        return None, None, error.outcome
    except Exception:
        log.exception("model failed")
        return None, None, "error"

    turn = _cleaned(turn)
    if turn.tool != FINAL_ANSWER:
        return turn, None, None
    try:
        return turn, FinalAnswer.model_validate(turn.arguments), None
    except ValidationError as error:
        log.warning("bad final answer: %s problems", error.error_count())
        return turn, None, "bad_output"


def _cleaned(turn: ModelTurn) -> ModelTurn:
    return ModelTurn(
        **vars(turn) | {"tool": clean(turn.tool), "arguments": clean(turn.arguments)}
    )


def _save_model_call(
    pool: ConnectionPool,
    ctx: RunContext,
    model: ChatModel,
    turn: ModelTurn | None,
    failed: str | None,
    started: float,
) -> None:
    with pool.connection() as conn:
        conn.execute(
            "insert into model_calls (tenant, run_event, model, prompt_version,"
            " is_fallback, outcome, tokens_in, tokens_out, cost_usd, latency_ms)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                ctx.tenant,
                ctx.run_event,
                turn.model if turn else model.name,
                turn.prompt_version if turn else model.prompt_version,
                turn.is_fallback if turn else False,
                failed or "ok",
                turn.tokens_in if turn else None,
                turn.tokens_out if turn else None,
                turn.cost_usd if turn else None,
                round((time.monotonic() - started) * 1000),
            ],
        )


def _renew(pool: ConnectionPool, ctx: RunContext, settings: Settings) -> None:
    with pool.connection() as conn:
        if not renew_lease(conn, ctx, settings.run_lease_seconds):
            raise LeaseLost(ctx)


def _shown_orders(
    conn: psycopg.Connection, ctx: RunContext, order_ids: list[str]
) -> list[dict[str, Any]]:
    """Facts for the customer's own orders. Any other ID gets the same "not found",
    whether it exists or not."""
    shown = []
    for written in order_ids:
        order = None
        if ids := mentioned_order_ids(written):
            order = find_order(conn, ctx.customer, min(ids))
        shown.append(order_facts(conn, order) if order else {"result": "not_found"})
    return shown


def _is_action(step: dict[str, Any]) -> bool:
    return step["tool"] != "find_my_orders" and step["result"]["result"] != "invalid"


def _action(step: dict[str, Any]) -> dict[str, Any]:
    result = step["result"]
    action = {"type": step["tool"], "result": result["result"]}
    if "order_id" in result:
        action["order_id"] = result["order_id"]
    return action


def _saved_steps(conn: psycopg.Connection, ctx: RunContext) -> list[dict[str, Any]]:
    """What the tools of this run did, from our own table and not from a checkpoint."""
    rows = conn.execute(
        "select tool, arguments, result from tool_results where run_event = %s"
        " order by step",
        [ctx.run_event],
    ).fetchall()
    return [{"tool": t, "arguments": a, "result": r} for t, a, r in rows]
