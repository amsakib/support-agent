"""The second model and the time limits. F1 to F3 and L4 are cases of
docs/design/07-evaluation.md."""

import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from typing import Any

import pytest
from conftest import Serve
from langchain_core.runnables import RunnableLambda
from langchain_core.runnables.config import ensure_config
from psycopg_pool import ConnectionPool

from support_agent.agent.fake_model import ScriptedModel, final
from support_agent.agent.models import (
    Conversation,
    FallbackModel,
    ModelFailed,
    ModelTurn,
    OpenRouterModel,
    foreign_letters,
)

ASK = Conversation(policy="", history=[], messages=["hi"], steps=[])
CANCEL = ("cancel_order", {"order_id": "ORD-1005"})
MESSAGE = {
    "event_id": "m1",
    "tenant": "bytekart",
    "from": "01766-126116",
    "seq": 1,
    "sent_at": "2026-12-21T10:00:00+06:00",
    "text": "please cancel ORD-1005",
}
SHORT = {"model_timeout_seconds": 0.3}


class Main(ScriptedModel):
    name = "main"


class Second(ScriptedModel):
    name = "second"


class Slow(Main):
    """Answers, but only after `seconds`."""

    def __init__(self, script: list[Any], seconds: float) -> None:
        super().__init__(script)
        self.seconds = seconds
        self.finished = Event()

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        time.sleep(self.seconds)
        try:
            return super().next_turn(conversation)
        finally:
            self.finished.set()


def soon() -> float:
    return time.monotonic() + 10


def rows(pool: ConnectionPool, query: str) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query).fetchall()


CALLS = "select model, is_fallback, outcome from model_calls order by id"


def test_f1_the_main_model_is_too_slow(serve: Serve, pool: ConnectionPool) -> None:
    main = Slow([CANCEL], seconds=0.8)
    second = Second([final("en", "Hello")])
    with serve(main, second, **SHORT) as client:
        started = time.monotonic()
        body = client.post("/webhook", json=MESSAGE).json()
        assert time.monotonic() - started < 0.8
        assert body["reply"] == "Hello"
        # Its answer still comes, and nobody uses it
        assert main.finished.wait(5)
    assert rows(pool, CALLS) == [("main", False, "timeout"), ("second", True, "ok")]
    assert rows(pool, "select count(*) from tool_results") == [(0,)]
    [[slow, fast]] = rows(
        pool, "select max(latency_ms), min(latency_ms) from model_calls"
    )
    assert slow >= 300 > fast  # each call has its own time


@pytest.mark.parametrize(
    ("turn", "outcome"),
    [
        (ModelFailed("error"), "error"),  # F2: it is down
        (RuntimeError("a bug in a library"), "error"),
        (final("fr", "Bonjour"), "bad_output"),  # F3: nonsense
        (final("bn", "খাবার फেরত নেওয়া যায় না"), "bad_output"),  # one Hindi letter
        (("final_answer", "just text"), "bad_output"),
        (("final_answer", {"language": "en", "refund": 1}), "bad_output"),
    ],
)
def test_f2_f3_the_main_model_fails(
    serve: Serve, pool: ConnectionPool, turn: Any, outcome: str
) -> None:
    with serve(Main([turn]), Second([final("en", "Hello")])) as client:
        body = client.post("/webhook", json=MESSAGE).json()
    assert body["reply"] == "Hello"
    assert rows(pool, CALLS) == [("main", False, outcome), ("second", True, "ok")]
    # The audit log names the one that answered
    replied = "select actor, model from audit_log where decision = 'replied'"
    assert rows(pool, replied) == [("second", "second")]


def test_l4_the_fallback_continues_after_a_cancellation(
    serve: Serve, pool: ConnectionPool
) -> None:
    main = Main([CANCEL, ModelFailed("error")])
    # By the finished steps this is its second turn. It never sees the first
    second = Second([ModelFailed("error"), final("en", "Anything else?")])
    with serve(main, second) as client:
        body = client.post("/webhook", json=MESSAGE).json()
    assert [action["result"] for action in body["actions"]] == ["cancelled"]
    assert "now cancelled" in body["reply"] and "Anything else?" in body["reply"]
    assert rows(pool, "select count(*) from refunds") == [(1,)]
    assert rows(pool, CALLS) == [
        ("main", False, "ok"),
        ("main", False, "error"),
        ("second", True, "ok"),
    ]


def test_both_models_fail(serve: Serve, pool: ConnectionPool) -> None:
    models = Main([ModelFailed("error")]), Second([ModelFailed("bad_output")])
    with serve(*models) as client:
        body = client.post("/webhook", json=MESSAGE).json()
    assert "to our team" in body["reply"]
    assert rows(pool, "select reason from handovers") == [("no model could answer",)]
    assert rows(pool, "select count(*) from refunds") == [(0,)]


def test_when_the_run_is_out_of_time_it_reports_what_it_did(
    serve: Serve, pool: ConnectionPool
) -> None:
    class SlowAfterTheTool(Main):
        def next_turn(self, conversation: Conversation) -> ModelTurn:
            time.sleep(5 if conversation.steps else 0)
            return super().next_turn(conversation)

    main = SlowAfterTheTool([CANCEL, final("en")])
    with serve(main, Second([]), run_limit_seconds=0.6) as client:
        started = time.monotonic()
        body = client.post("/webhook", json=MESSAGE).json()
        assert time.monotonic() - started < 2
    assert "now cancelled" in body["reply"] and "to our team" in body["reply"]
    assert rows(pool, "select reason from handovers") == [("out of time",)]
    assert rows(pool, CALLS) == [("main", False, "ok"), ("main", False, "timeout")]


def test_after_the_time_limit_no_model_is_asked() -> None:
    asked = FallbackModel(Main([CANCEL])).ask(ASK, ends_at=time.monotonic())
    assert (asked.turn, asked.calls, asked.failed) == (None, [], "out of time")


def test_a_failed_call_keeps_its_cost() -> None:
    failed = ModelFailed("bad_output", cost_usd=0.002)
    asked = FallbackModel(Main([failed]), Second([CANCEL])).ask(ASK, soon())
    assert [call.cost_usd for call in asked.calls] == [0.002, None]


def test_the_call_stays_in_its_trace() -> None:
    """LangChain finds the trace through a context variable, and the call runs in
    another thread."""
    seen: list[Any] = []

    class Traced(Main):
        def next_turn(self, conversation: Conversation) -> ModelTurn:
            seen.append(ensure_config()["metadata"].get("event"))
            return super().next_turn(conversation)

    chain = FallbackModel(Traced([CANCEL]))
    run = RunnableLambda(lambda _: chain.ask(ASK, soon()).failed)
    assert run.invoke(None, {"metadata": {"event": 7}}) is None
    assert seen == [7]


@pytest.fixture
def dripping() -> Iterator[str]:
    """A server that sends a space every 50 ms, and never an answer."""
    stop = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            while not stop.wait(0.05):
                self.wfile.write(b" ")

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, args=[0.01], daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    stop.set()
    server.shutdown()
    server.server_close()


def test_an_answer_that_drips_in_is_too_slow(dripping: str) -> None:
    """Each piece comes in time, so the timeout of the HTTP client never ends this."""
    model = OpenRouterModel("maker/model", "key", timeout=0.3, url=dripping)
    started = time.monotonic()
    asked = FallbackModel(model, Second([CANCEL]), timeout=0.3).ask(ASK, soon())
    assert time.monotonic() - started < 1
    assert [call.outcome for call in asked.calls] == ["timeout", "ok"]


@pytest.mark.parametrize(
    ("language", "text", "strange"),
    [
        ("bn", "মধু (Honey 500g) ফেরত নেওয়া যায় না।", ""),
        ("bn", "নष্ট, нужন", "षнуж"),
        ("banglish", "Kon order ti jante chan?", ""),
        ("banglish", "Kon order ti janতে chan?", "ত"),
        ("en", "Café: 7 days – “sealed” only, it's fine 👍", ""),
        ("en", "", ""),
    ],
)
def test_letters_of_another_alphabet(language: str, text: str, strange: str) -> None:
    assert foreign_letters(language, text) == set(strange)
