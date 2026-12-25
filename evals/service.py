"""The whole service in this process, with a database and a payment provider of its own.

The evaluation sends its messages through the real webhook. Afterwards it does the work
of the worker, and looks at what happened: orders, refunds, the provider's own list.

Every case starts from the same data, so its result does not depend on the others.
"""

import json
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import psycopg
from fake_provider import FakeProvider, Step
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from support_agent.agent.fake_model import FakeModel, ScriptedModel
from support_agent.agent.graph import open_checkpointer, run
from support_agent.agent.models import (
    FINAL_ANSWER,
    Conversation,
    FallbackModel,
    ModelFailed,
    ModelTurn,
    create_model,
)
from support_agent.agent.rules_only import RulesOnlyModel
from support_agent.agent.runs import continue_one
from support_agent.api import create_app
from support_agent.bootstrap import EXPORT
from support_agent.config import Settings
from support_agent.db.migrate import migrate
from support_agent.messages.handovers import hand_over_one_held
from support_agent.orders import report
from support_agent.orders.cleaning import Hold, Order
from support_agent.orders.store import load_orders
from support_agent.policies.store import seed
from support_agent.refunds.payments import PaymentClient
from support_agent.refunds.sending import send_one

SAMPLES = Path(__file__).parents[1] / "data-pack" / "events.jsonl"
FIRST_MESSAGE = datetime.fromisoformat("2026-12-21T10:00:00+06:00")  # as in the samples
GIVE_UP_AFTER = 15  # seconds for the worker's part of one case


@dataclass
class Observed:
    """What one case did. Only plain values, because it is saved as JSON."""

    # One for each event: its ID, text, final reply, actions, policy version, ...
    events: list[dict[str, Any]] = field(default_factory=list)
    http_errors: list[int] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)  # tool calls, in order
    answers: list[dict[str, Any]] = field(default_factory=list)  # the model's own words
    orders: dict[str, str] = field(default_factory=dict)  # only what has changed
    refunds: dict[str, dict[str, Any]] = field(default_factory=dict)
    provider: list[str] = field(default_factory=list)  # the money that moved
    handovers: list[str] = field(default_factory=list)  # why a person is needed
    model_calls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def cost_usd(self) -> float:
        return sum(call["cost_usd"] or 0 for call in self.model_calls)


class CaseModel(ScriptedModel):
    """Says what the case tells it to say. It can also fail, as the case wants."""

    prompt_version = "none"

    def __init__(
        self,
        name: str,
        scripts: dict[tuple[str, ...], list[Any]],
        fails: str | None = None,
        after: int = 0,  # it works for so many steps first
    ) -> None:
        super().__init__([])
        self.name = name
        self._scripts = scripts
        self._fails = fails
        self._after = after

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        if self._fails and len(conversation.steps) >= self._after:
            match self._fails:
                case "slow":
                    time.sleep(1.5)  # longer than any time limit of these cases
                case "nonsense":
                    return ModelTurn(FINAL_ANSWER, {"mood": 7}, self.name, "none")
            raise ModelFailed("error", self._fails)
        script = self._scripts.get(tuple(conversation.messages))
        if script is None:  # the client's samples
            return replace(FakeModel().next_turn(conversation), model=self.name)
        return self._play(script, conversation)


def scripted_models(case: dict[str, Any]) -> FallbackModel:
    scripts = {
        (message["text"],): _calls(message["model"])
        for message in messages_of(case)
        if "model" in message
    }
    main = CaseModel("main", scripts, **case.get("main", {}))
    fallback = CaseModel("fallback", scripts, **case.get("fallback", {}))
    timeout = settings_of(case).model_timeout_seconds
    return FallbackModel(main, fallback, RulesOnlyModel(), timeout=timeout)


def real_models(openrouter_api_key: str) -> FallbackModel:
    """Exactly what the live service uses."""
    settings = Settings("unused", "unused", openrouter_api_key=openrouter_api_key)
    return create_model(settings)


def _calls(written: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    """`- cancel_order: {order_id: ORD-1005}` in a case is one call of the model."""
    return [call for step in written for call in step.items()]


def settings_of(case: dict[str, Any], url: str = "", provider: str = "") -> Settings:
    changes = case.get("settings", {})
    return Settings(url, provider, version="evaluation", **changes)


def messages_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    """The messages of a case, complete. `sample: e01` is a line of events.jsonl."""
    complete = []
    for place, message in enumerate(case["messages"]):
        if "sample" in message:
            line = sample(message["sample"])
            event = {name: line[name] for name in line if name != "tenant"}
            event["brand"] = line["tenant"]
        else:
            event = {
                "event_id": f"{case['id']}-{place + 1}",
                "brand": case.get("brand"),
                "from": case.get("from"),
                "seq": place + 1,
                "sent_at": (FIRST_MESSAGE + timedelta(minutes=place)).isoformat(),
            }
        complete.append(event | message)
    return complete


@cache
def sample(event_id: str) -> dict[str, Any]:
    lines = SAMPLES.read_text(encoding="utf-8").splitlines()
    return next(one for one in map(json.loads, lines) if one["event_id"] == event_id)


@cache
def export_orders() -> tuple[Order, ...]:
    return tuple(report.load(EXPORT).orders)


class Service:
    def __init__(self, url: str) -> None:
        self._url = url

    def play(self, case: dict[str, Any], models: FallbackModel) -> Observed:
        with psycopg.connect(self._url) as conn:
            _fresh_data(conn, case)
        with FakeProvider() as provider:
            provider.send_script = [
                Step[step] if isinstance(step, str) else step
                for step in case.get("provider", [])
            ]
            settings = settings_of(case, self._url, provider.url)
            app = create_app(settings, models)
            with TestClient(app, raise_server_exceptions=False) as client:
                observed = self._send_all(case, client, settings)
            observed.provider = sorted(
                f"{one['tenant']} {one['order_id']} {one['amount_bdt']}"
                for one in provider.refunds
            )
        with psycopg.connect(self._url) as conn:
            _look(conn, case, observed)
        return observed

    def _send_all(
        self, case: dict[str, Any], client: TestClient, settings: Settings
    ) -> Observed:
        observed = Observed()

        def send(message: dict[str, Any]) -> dict[str, Any]:
            event = {
                name: message[name]
                for name in ("event_id", "from", "seq", "sent_at", "text")
            }
            answer = client.post("/webhook", json=event | {"tenant": message["brand"]})
            if answer.status_code != 200:
                observed.http_errors.append(answer.status_code)
                return {"status": "error", "reply": None, "actions": []}
            return answer.json()

        messages = messages_of(case)
        first: dict[str, str] = {}
        for message in messages:
            copies = [message] * message.get("copies", 1)
            if message.get("at_once"):
                with ThreadPoolExecutor(len(copies)) as threads:
                    answers = list(threads.map(send, copies))
            else:
                answers = [send(copy) for copy in copies]
            first[message["event_id"]] = answers[0]["status"]
            if message.get("then") == "worker":
                _work(client, settings)
        _work(client, settings)
        # Each one again: the reply that the channel has in the end
        for message in messages:
            final = send(message)
            observed.events.append(
                {
                    "event_id": message["event_id"],
                    "brand": message["brand"],
                    "from": message["from"],
                    "text": message["text"],
                    "first_status": first[message["event_id"]],
                    "status": final["status"],
                    "reply": final["reply"] or "",
                    "actions": final["actions"],
                    "policy_version": final.get("policy_version"),
                }
            )
        return observed


def _work(client: TestClient, settings: Settings) -> None:
    """What the worker does, until nothing is left to do."""
    state = client.app.state
    provider = PaymentClient(
        settings.payment_url,
        send_timeout=settings.payment_timeout_seconds,
        find_timeout=settings.payment_check_timeout_seconds,
    )
    end = time.monotonic() + GIVE_UP_AFTER
    while time.monotonic() < end:
        with state.pool.connection() as conn:
            busy = hand_over_one_held(conn)
        busy = send_one(state.pool, provider, settings) or busy
        busy = (
            continue_one(
                state.pool,
                lambda ctx: run(state.agent, state.pool, ctx, settings),
                settings,
            )
            or busy
        )
        if busy:
            continue
        with state.pool.connection() as conn:
            [left] = conn.execute(
                "select (select count(*) from refunds"
                "  where state in ('approved', 'sending'))"
                # A message that waits longer than we do is a result, not work
                " + (select count(*) from events where state = 'received' or"
                "  wait_until < now() + make_interval(secs => %s))",
                [GIVE_UP_AFTER],
            ).fetchone()
        if not left:
            return
        time.sleep(0.02)


def _fresh_data(conn: psycopg.Connection, case: dict[str, Any]) -> None:
    tables = conn.execute(
        "select tablename from pg_tables"
        " where schemaname = 'public' and tablename not like '%migrations'"
    ).fetchall()
    names = sql.SQL(", ").join(sql.Identifier(name) for (name,) in tables)
    conn.execute(sql.SQL("truncate {} restart identity cascade").format(names))
    load_orders(conn, [*export_orders(), *_extra_orders(case)])
    seed(conn)
    for policy in case.get("policies", []):
        conn.execute(
            "insert into policies (tenant, version, effective_from, body,"
            " cancel_until, cancel_payment, address_until, created_by)"
            " values (%(brand)s, %(version)s, %(effective_from)s, %(body)s,"
            " %(cancel_until)s, %(cancel_payment)s, %(address_until)s, 'evaluation')",
            policy,
        )


def _extra_orders(case: dict[str, Any]) -> Iterator[Order]:
    for order in case.get("orders", []):
        yield Order(
            tenant=order["brand"],
            order_id=order["order_id"],
            phone=order["from"],
            item=order["item"],
            qty=1,
            total_bdt=order["total_bdt"],
            order_date=None,
            status=order["status"],
            payment=order["payment"],
            holds=frozenset(map(Hold, order.get("holds", []))),
        )


def _look(conn: psycopg.Connection, case: dict[str, Any], observed: Observed) -> None:
    before = {
        (order.tenant, order.order_id): order.status
        for order in [*export_orders(), *_extra_orders(case)]
    }
    for tenant, order_id, status, address in conn.execute(
        "select tenant, order_id, status, delivery_address from orders"
    ):
        if status != before[tenant, order_id]:
            observed.orders[f"{tenant} {order_id}"] = status
        if address is not None:
            observed.orders[f"{tenant} {order_id}"] = f"address: {address}"
    for tenant, order_id, state, amount, photo in conn.execute(
        "select tenant, order_id, state, amount_bdt, photo_required from refunds"
    ):
        observed.refunds[f"{tenant} {order_id}"] = {
            "state": state,
            "amount_bdt": amount,
            "photo_required": photo,
        }
    observed.steps = [
        {"tool": tool, "arguments": arguments, "result": result}
        for tool, arguments, result in conn.execute(
            "select tool, arguments, result from tool_results order by at, step"
        )
    ]
    observed.answers = [
        answer
        for (answer,) in conn.execute(
            "select inputs -> 'answer' from audit_log"
            " where decision in ('replied', 'handed_over')"
            " and jsonb_typeof(inputs -> 'answer') = 'object' order by id"
        )
    ]
    observed.handovers = [
        reason for (reason,) in conn.execute("select reason from handovers order by id")
    ]
    observed.model_calls = [
        {
            "model": model,
            "prompt": prompt,
            "outcome": outcome,
            "cost_usd": float(cost) if cost is not None else None,
        }
        for model, prompt, outcome, cost in conn.execute(
            "select model, prompt_version, outcome, cost_usd from model_calls order by id"
        )
    ]
    latency = dict(conn.execute("select event_id, latency_ms from events").fetchall())
    for event in observed.events:
        event["latency_ms"] = latency.get(event["event_id"])


def start_services(url: str, names: Sequence[str]) -> list[Service]:
    """One service for each name, with a database of that name. They can work at the
    same time. An old database of that name is deleted first. The new one stays, so that
    a failure can be looked at."""
    with psycopg.connect(url, autocommit=True) as admin:
        for name in names:
            database = sql.Identifier(name)
            admin.execute(
                sql.SQL("drop database if exists {} with (force)").format(database)
            )
            admin.execute(sql.SQL("create database {}").format(database))
    started = []
    for name in names:
        own = make_conninfo(url, dbname=name)
        migrate(own)
        with open_checkpointer(own) as checkpointer:
            checkpointer.setup()
        started.append(Service(own))
    return started
