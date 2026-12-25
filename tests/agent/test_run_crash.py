"""The process dies at each point in the table of docs/design/03-message-flow.md.

Every test ends the same way: the order is handled once, and the customer has one
reply. Where a signal from outside can hit the right moment, a real process is killed.
The other moments last microseconds, so those tests build what a dead process leaves
behind.
"""

import subprocess
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from conftest import API_PORT, TEST_URL
from psycopg_pool import ConnectionPool
from rows import add_event, load_export, sample
from waiting import wait_until

from support_agent.agent.fake_model import ScriptedModel, final
from support_agent.agent.graph import Agent, build_graph, open_checkpointer, run
from support_agent.agent.models import Conversation, FallbackModel, ModelTurn
from support_agent.agent.runs import RunContext, continue_one, take_lease
from support_agent.agent.tools import execute
from support_agent.config import Settings
from support_agent.messages.intake import read_event

SETTINGS = Settings(TEST_URL, "http://never-called")
CANCEL = ("cancel_order", {"order_id": "ORD-1005"})
SCRIPT = [CANCEL, final("en", "Bye")]


class Counting(ScriptedModel):
    """Remembers after how many steps it was asked."""

    def __init__(self, script: list[Any]) -> None:
        super().__init__(script)
        self.asked_after: list[int] = []

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        self.asked_after.append(len(conversation.steps))
        return super().next_turn(conversation)


type Build = Callable[[ScriptedModel], Agent]


@pytest.fixture
def build(pool: ConnectionPool) -> Iterator[Build]:
    with pool.connection() as conn:
        load_export(conn)
    with open_checkpointer(TEST_URL) as checkpointer:
        yield lambda model: build_graph(
            FallbackModel(model), checkpointer, pool, SETTINGS
        )


def rows(pool: ConnectionPool, query: str) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query).fetchall()


def begin(pool: ConnectionPool) -> RunContext:
    with pool.connection() as conn:
        event = add_event(
            conn, "bytekart", phone="+8801766126116", body="cancel ORD-1005"
        )
        ctx = take_lease(conn, read_event(conn, event), 30)
    assert ctx is not None
    return ctx


def stop_before(node: str, agent: Agent, pool: ConnectionPool, ctx: RunContext) -> None:
    """Run up to this node, with everything before it saved. Then the process "dies"."""

    class UpTo:
        get_state = staticmethod(agent.get_state)

        @staticmethod
        def invoke(*args: Any, **more: Any) -> Any:
            return agent.invoke(*args, **more, interrupt_before=[node])

    run(UpTo, pool, ctx, SETTINGS)  # type: ignore[arg-type]
    assert rows(pool, "select state from events") == [("received",)]


def continue_after_the_lease(agent: Agent, pool: ConnectionPool) -> None:
    assert not continue_one(pool, lambda _: None, SETTINGS)  # its lease still runs
    rows(pool, "update customers set run_lease_until = now() returning 1")
    assert continue_one(pool, lambda ctx: run(agent, pool, ctx, SETTINGS), SETTINGS)
    assert not continue_one(pool, lambda _: None, SETTINGS)


def assert_cancelled_once(pool: ConnectionPool) -> None:
    [[state, reply, actions, attempts]] = rows(
        pool, "select state, reply, actions, run_attempts from events"
    )
    assert (state, attempts) == ("done", 2)
    assert "now cancelled" in reply and reply.endswith("Bye")
    # Not "already_cancelled": the saved result is used, the tool did not act again
    assert actions == [
        {"type": "cancel_order", "result": "cancelled", "order_id": "ORD-1005"}
    ]
    assert rows(pool, "select order_id, state from refunds") == [
        ("ORD-1005", "approved")
    ]
    assert rows(pool, "select step, tool from tool_results") == [(0, "cancel_order")]
    decided = "select count(*) from audit_log where decision = 'cancelled'"
    assert rows(pool, decided) == [(1,)]
    assert rows(pool, "select count(*) from handovers") == [(0,)]


def test_before_the_first_checkpoint(pool: ConnectionPool, build: Build) -> None:
    begin(pool)  # it has the lease, and then it died
    model = Counting(SCRIPT)
    continue_after_the_lease(build(model), pool)
    assert_cancelled_once(pool)
    assert model.asked_after == [0, 1]


def test_after_the_answer_before_the_tool(pool: ConnectionPool, build: Build) -> None:
    stop_before("run_tool", build(ScriptedModel(SCRIPT)), pool, begin(pool))
    # The new process has a model that would decide something else now
    model = Counting([("handover_to_human", {"reason": "changed my mind"}), SCRIPT[1]])
    continue_after_the_lease(build(model), pool)
    assert_cancelled_once(pool)
    assert model.asked_after == [1]  # it was not asked for the first step again


def test_after_the_tool_before_the_next_checkpoint(
    pool: ConnectionPool, build: Build
) -> None:
    ctx = begin(pool)
    stop_before("run_tool", build(ScriptedModel(SCRIPT)), pool, ctx)
    execute(pool, ctx, 0, *CANCEL)  # done and committed, but LangGraph does not know
    model = Counting(SCRIPT)
    continue_after_the_lease(build(model), pool)
    assert_cancelled_once(pool)
    assert model.asked_after == [1]


def test_after_the_last_step_before_the_reply_is_saved(
    pool: ConnectionPool, build: Build
) -> None:
    stop_before("finish", build(ScriptedModel(SCRIPT)), pool, begin(pool))
    model = Counting(SCRIPT)
    continue_after_the_lease(build(model), pool)
    assert_cancelled_once(pool)
    assert model.asked_after == []


def test_a_message_that_never_got_a_run(pool: ConnectionPool, build: Build) -> None:
    """The process died right after it had saved the message."""
    with pool.connection() as conn:
        add_event(conn, "bytekart", phone="+8801766126116", body="cancel ORD-1005")
    agent = build(ScriptedModel(SCRIPT))

    def go(ctx: RunContext) -> None:
        run(agent, pool, ctx, SETTINGS)

    assert not continue_one(pool, go, SETTINGS)  # the API may be about to start it
    rows(pool, "update events set received_at = now() - interval '31 s' returning 1")
    assert continue_one(pool, go, SETTINGS)
    assert rows(pool, "select state from events") == [("done",)]


def test_a_run_that_fails_does_not_stop_the_worker(
    pool: ConnectionPool, build: Build
) -> None:
    begin(pool)
    rows(pool, "update customers set run_lease_until = now() returning 1")

    def broken(_: RunContext) -> None:
        raise RuntimeError("a bug")

    assert continue_one(pool, broken, SETTINGS)
    assert rows(pool, "select state, run_attempts from events") == [("received", 2)]


# Real processes from here


def post_in_background(event: dict[str, Any], threads: ThreadPoolExecutor) -> None:
    def post() -> None:
        with pytest.raises(httpx.HTTPError):  # the connection breaks: we kill it
            httpx.post(f"http://127.0.0.1:{API_PORT}/webhook", json=event, timeout=60)

    threads.submit(post)


def wait_for_api() -> None:
    def answers() -> bool:
        try:
            httpx.get(f"http://127.0.0.1:{API_PORT}/health")
        except httpx.HTTPError:
            return False
        return True

    wait_until(answers)


def assert_e01_is_finished_once(pool: ConnectionPool) -> None:
    wait_until(lambda: rows(pool, "select state from events") == [("done",)])
    assert rows(pool, "select order_id, state from refunds") == [
        ("ORD-2001", "needs_approval")
    ]
    created = "select count(*) from audit_log where actor = 'create_refund'"
    assert rows(pool, created) == [(1,)]
    assert rows(pool, "select count(*) from handovers") == [(0,)]


def test_killed_while_the_model_is_thinking(
    pool: ConnectionPool,
    start_api: Callable[..., subprocess.Popen],
    start_worker: Callable[..., subprocess.Popen],
) -> None:
    api = start_api("stuck")
    wait_for_api()
    with ThreadPoolExecutor(1) as threads:
        post_in_background(sample("e01"), threads)
        wait_until(lambda: rows(pool, "select count(*) from checkpoints") >= [(1,)])
        api.kill()
        api.wait()
    assert rows(pool, "select count(*) from model_calls") == [(0,)]

    start_worker(model_timeout_seconds=1.4, run_lease_seconds=3)
    assert_e01_is_finished_once(pool)


def test_killed_in_the_middle_of_a_tool(
    pool: ConnectionPool,
    start_api: Callable[..., subprocess.Popen],
    start_worker: Callable[..., subprocess.Popen],
) -> None:
    """The test holds the order, so the tool stops inside its open transaction."""
    api = start_api()
    wait_for_api()
    with ThreadPoolExecutor(1) as threads, pool.connection() as conn:
        conn.execute(
            "select 1 from orders where tenant = 'aurora'"
            " and order_id = 'ORD-2001' for update"
        )
        post_in_background(sample("e01"), threads)
        wait_until(
            lambda: (
                rows(
                    pool,
                    "select count(*) from pg_stat_activity"
                    " where datname = current_database()"
                    " and wait_event_type = 'Lock' and query like '%from orders%'",
                )
                == [(1,)]
            )
        )
        api.kill()
        api.wait()
    assert rows(pool, "select tool from tool_results") == [("find_my_orders",)]
    assert rows(pool, "select count(*) from refunds") == [(0,)]

    start_worker(model_timeout_seconds=1.4, run_lease_seconds=3)
    assert_e01_is_finished_once(pool)

    # The customer's side sends the message again and gets the reply
    start_api()
    wait_for_api()
    url = f"http://127.0.0.1:{API_PORT}/webhook"
    body = httpx.post(url, json=sample("e01")).json()
    assert (body["status"], len(body["actions"])) == ("done", 1)
