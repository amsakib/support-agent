"""50 messages at the same moment, while two people approve the same refund.

    uv run --env-file .env python evals/load_test.py                 free, about a minute
    uv run --env-file .env python evals/load_test.py --model real    10 messages, < USD 0.01

The API, the worker and the client's unchanged payment mock are real processes, with the
production settings. They get a database and a port of their own, so the local app is not
touched. The customers and their orders are invented.

Both write what they saw to reports/load-test/ and then reports/load-test.md. The exit
code is 1 when one of the conditions of docs/design/07-evaluation.md is not true.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from report import percentile
from run import BANGLADESH
from service import start_services

from support_agent.orders.cleaning import Order
from support_agent.orders.store import load_orders
from support_agent.policies.store import seed
from support_agent.staff.add_approver import save as save_approver

ROOT = Path(__file__).parents[1]
RESULTS = ROOT / "reports" / "load-test"
REPORT = ROOT / "reports" / "load-test.md"
DATABASE = "support_agent_load"  # deleted and created again by every run
GIVE_UP_AFTER = 240  # seconds, for the refunds to end
PAGE_EVERY = 3  # seconds, as the staff pages do
APPROVERS = ("First approver", "Second approver")


@dataclass(frozen=True)
class Message:
    order: Order
    seq: int
    text: str
    copies: int = 1  # sent so many times at the same moment
    after: float = 0  # seconds after the others, so that `seq` 1 comes behind 2

    @property
    def body(self) -> dict[str, Any]:
        return {
            "event_id": f"load-{self.order.tenant}-{self.order.order_id}-{self.seq}",
            "tenant": self.order.tenant,
            "from": self.order.phone,
            "seq": self.seq,
            "sent_at": datetime.now(UTC).isoformat(),
            "text": self.text,
        }


def messages_for(model: str) -> list[Message]:
    """How many of each: a cancellation with a refund, sent twice. One without a refund.
    Two messages in the wrong order. A question."""
    twice, once, pairs, questions = (8, 4, 5, 20) if model == "fake" else (2, 1, 1, 3)
    orders = iter(range(1, 1000))
    messages = []
    for _ in range(twice):
        order = _order(next(orders), payment="bKash")
        messages.append(Message(order, 1, f"Please cancel {order.order_id}", copies=2))
    for _ in range(once):
        order = _order(next(orders))
        messages.append(Message(order, 1, f"Please cancel {order.order_id}"))
    for _ in range(pairs):
        order = _order(next(orders))
        messages.append(Message(order, 2, f"Please cancel {order.order_id}"))
        question = f"Where is my order {order.order_id}?"
        messages.append(Message(order, 1, question, after=0.5))
    for number in range(questions):
        brand = ("aurora", "bytekart", "greenleaf")[number % 3]
        order = _order(next(orders), tenant=brand)
        messages.append(Message(order, 1, f"Where is my order {order.order_id}?"))
    return messages


def _order(
    number: int, *, tenant: str = "bytekart", payment: str = "COD", total: int = 1500
) -> Order:
    return Order(
        tenant=tenant,
        order_id=f"ORD-{8000 + number}",
        phone=f"+88017000{number:05}",
        item="Load test item",
        qty=1,
        total_bdt=total,
        order_date=None,
        status="placed",
        payment=payment,
        holds=frozenset(),
    )


# Above the automatic limit, so a person decides. This customer stays quiet meanwhile:
# a new message would stop the approval, as it should
TO_APPROVE = _order(999, payment="bKash", total=9000)


@dataclass
class Seen:
    """Everything that was answered. Times in seconds."""

    codes: list[int] = field(default_factory=list)  # of every request
    webhook: list[float] = field(default_factory=list)
    pages: list[float] = field(default_factory=list)
    health: list[float] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def ask(self, times: list[float], call: Callable[[], httpx.Response]) -> Any:
        started = time.monotonic()
        answer = call()
        with self.lock:
            times.append(time.monotonic() - started)
            self.codes.append(answer.status_code)
        return answer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("fake", "real"), default="fake")
    parser.add_argument("--report", action="store_true", help="only write the report")
    options = parser.parse_args()
    if not options.report:
        result = measure(options.model)
        RESULTS.mkdir(parents=True, exist_ok=True)
        text = json.dumps(result, indent=2, ensure_ascii=False)
        (RESULTS / f"{options.model}.json").write_text(text + "\n", encoding="utf-8")
    REPORT.write_text(describe(load("fake"), load("real")), encoding="utf-8")
    print(REPORT.read_text(encoding="utf-8"))
    failed = [one for one in (load("fake"), load("real")) if one and not passed(one)]
    return 1 if failed else 0


def load(model: str) -> dict[str, Any] | None:
    file = RESULTS / f"{model}.json"
    return json.loads(file.read_text(encoding="utf-8")) if file.exists() else None


def measure(model: str) -> dict[str, Any]:
    url = make_conninfo(os.environ["DATABASE_URL"], dbname=DATABASE)
    messages = messages_for(model)
    start_services(os.environ["DATABASE_URL"], [DATABASE])
    with psycopg.connect(url) as conn:
        orders = {message.order.phone: message.order for message in messages}
        load_orders(conn, [*orders.values(), TO_APPROVE])
        seed(conn)
        tokens = [save_approver(conn, name, ["bytekart"]) for name in APPROVERS]

    provider, api = (f"http://127.0.0.1:{_free_port()}" for _ in range(2))
    environment = os.environ | {
        "DATABASE_URL": url,
        "PAYMENT_URL": provider,
        "SESSION_SECRET": "only for the load test, 32 characters",
        "WEBHOOK_SECRET": "",
        "LANGFUSE_PUBLIC_KEY": "",  # no traces of a test
        "LANGFUSE_SECRET_KEY": "",
        "FAKE_MODEL": "0" if model == "real" else "1",
    }
    commands = [
        ([ROOT / "data-pack" / "mock_payments.py"], {"PORT": provider.split(":")[-1]}),
        ([ROOT / "evals" / "load_api.py", api.split(":")[-1], model], {}),
        (["-m", "support_agent.worker"], {}),
    ]
    processes = []
    with tempfile.TemporaryFile("w+") as log:
        try:
            for command, more in commands:
                processes.append(
                    subprocess.Popen(
                        [sys.executable, *map(str, command)],
                        env=environment | more,
                        stdout=log,
                        stderr=log,
                    )
                )
            _wait_until_healthy(api)
            return _run(model, messages, url, api, provider, tokens)
        except BaseException:
            log.seek(0)
            print(log.read()[-5000:], file=sys.stderr)
            raise
        finally:
            for process in processes:
                process.kill()
                process.wait()


def _run(
    model: str,
    messages: list[Message],
    url: str,
    api: str,
    provider: str,
    tokens: list[str],
) -> dict[str, Any]:
    seen = Seen()
    client = httpx.Client(
        base_url=api,
        timeout=40,
        trust_env=False,
        limits=httpx.Limits(max_connections=200),
    )
    # The cookie is only for HTTPS, so httpx would not send it to this address itself
    sessions = [
        {"Cookie": client.post("/login", data={"token": one}).headers["set-cookie"]}
        for one in tokens
    ]
    with psycopg.connect(url, autocommit=True) as conn:
        refund = _refund_to_approve(conn, client)
        sending = [message for message in messages for _ in range(message.copies)]
        start = threading.Barrier(len(sending) + len(sessions))
        stop = threading.Event()

        def send(message: Message) -> dict[str, Any]:
            start.wait()
            time.sleep(message.after)
            answer = seen.ask(
                seen.webhook, lambda: client.post("/webhook", json=message.body)
            )
            return answer.json()

        def approve(session: dict[str, str]) -> httpx.Response:
            start.wait()
            time.sleep(1)  # now every message is being answered
            return seen.ask(
                seen.pages,
                lambda: client.post(
                    f"/refunds/{refund}/approve",
                    data={"seen_messages": 1},
                    headers=session,
                ),
            )

        def look(address: str, times: list[float], headers: dict[str, str]) -> None:
            while not stop.wait(PAGE_EVERY):
                seen.ask(times, lambda: client.get(address, headers=headers))

        with ThreadPoolExecutor(len(sending) + len(sessions) + 3) as threads:
            looking = [
                threads.submit(look, "/queue?live=1", seen.pages, session)
                for session in sessions
            ]
            looking.append(threads.submit(look, "/health", seen.health, {}))
            try:
                approvals = [threads.submit(approve, one) for one in sessions]
                answers = [
                    one.result()
                    for one in [threads.submit(send, one) for one in sending]
                ]
                seconds_refunds = _wait_until_done(conn)
            finally:
                stop.set()
            for one in looking:
                one.result()
        first = Counter(answer["status"] for answer in answers)

        # Every message once more: what does the channel have in the end?
        again = [client.post("/webhook", json=message.body) for message in messages]
        seen.codes += [answer.status_code for answer in again]
        return _result(
            model,
            messages,
            seen,
            conn,
            provider,
            approvals,
            again,
            first,
            seconds_refunds,
        )


def _refund_to_approve(conn: psycopg.Connection, client: httpx.Client) -> int:
    """Made before the measurement, by a message like all others."""
    message = Message(TO_APPROVE, 1, f"Please cancel {TO_APPROVE.order_id}")
    client.post("/webhook", json=message.body).raise_for_status()
    row = conn.execute(
        "select id from refunds where order_id = %s and state = 'needs_approval'",
        [TO_APPROVE.order_id],
    ).fetchone()
    if row is None:
        raise RuntimeError("The model did not cancel, so there is nothing to approve")
    return row[0]


def _wait_until_done(conn: psycopg.Connection) -> float:
    started = time.monotonic()
    while time.monotonic() - started < GIVE_UP_AFTER:
        [left] = conn.execute(
            "select (select count(*) from refunds where state in ('approved', 'sending'))"
            " + (select count(*) from events where state <> 'done')"
        ).fetchone()
        if not left:
            break
        time.sleep(0.5)
    return time.monotonic() - started


def _result(
    model: str,
    messages: list[Message],
    seen: Seen,
    conn: psycopg.Connection,
    provider: str,
    approvals: list[Any],
    again: list[httpx.Response],
    first: Counter[str],
    seconds_refunds: float,
) -> dict[str, Any]:
    paid = httpx.get(f"{provider}/refunds", trust_env=False).json()["refunds"]
    per_order = Counter(f"{one['tenant']} {one['order_id']}" for one in paid)
    wanted = {
        f"{one.order.tenant} {one.order.order_id}"
        for one in messages
        if one.order.payment != "COD"
    } | {f"{TO_APPROVE.tenant} {TO_APPROVE.order_id}"}

    def count(query: str) -> int:
        return conn.execute(query).fetchone()[0]

    answers = [one.result() for one in approvals]
    loser = next((one.text for one in answers if one.status_code == 409), "")
    winner = conn.execute(
        "select decided_by from refunds where order_id = %s", [TO_APPROVE.order_id]
    ).fetchone()[0]
    return {
        "model": model,
        "when": datetime.now(BANGLADESH).isoformat(timespec="minutes"),
        "requests": sum(message.copies for message in messages),
        "events": len(messages),
        "duplicates": sum(message.copies - 1 for message in messages),
        "out_of_order": sum(message.after > 0 for message in messages),
        "codes": dict(sorted(Counter(map(str, seen.codes)).items())),
        "events_stored": count("select count(*) from events") - 1,  # the one before
        "events_answered": sum(one.json()["status"] == "done" for one in again),
        "first_answers": dict(first),
        "cancelled_twice": count(
            "select count(*) from (select 1 from tool_results"
            " where tool = 'cancel_order' and result ->> 'result' = 'cancelled'"
            " group by result ->> 'order_id' having count(*) > 1) as twice"
        ),
        "orders_cancelled": count(
            "select count(*) from orders where status = 'cancelled'"
        ),
        "refunds": dict(
            conn.execute("select state, count(*) from refunds group by 1").fetchall()
        ),
        "paid_orders": len(per_order),
        "paid_twice": sorted(one for one, times in per_order.items() if times > 1),
        "paid_not_wanted": sorted(set(per_order) - wanted),
        "approvals": sorted(one.status_code for one in answers),
        "second_was_told": winner in APPROVERS
        and f"Already approved by {winner}" in loser,
        "webhook": _times(seen.webhook),
        "pages": _times(seen.pages),
        "health": _times(seen.health),
        "seconds_until_all_paid": round(seconds_refunds, 1),
        "cost_usd": float(count("select coalesce(sum(cost_usd), 0) from model_calls")),
    }


def _times(seconds: list[float]) -> dict[str, float]:
    return {
        "count": len(seconds),
        "median": round(percentile(seconds, 0.5), 2),
        "p95": round(percentile(seconds, 0.95), 2),
        "longest": round(max(seconds), 2),
    }


def conditions(one: dict[str, Any]) -> list[tuple[str, bool, str]]:
    """What must be true, if it is, and what was seen."""
    errors = sum(count for code, count in one["codes"].items() if code >= "500")
    states = ", ".join(f"{count} `{state}`" for state, count in one["refunds"].items())
    return [
        (
            "No server errors",
            errors == 0,
            ", ".join(f"{count} x {code}" for code, count in one["codes"].items()),
        ),
        (
            "One stored result per event",
            one["events_stored"] == one["events_answered"] == one["events"]
            and one["cancelled_twice"] == 0,
            (
                f"{one['requests']} requests, {one['events']} different messages,"
                f" {one['events_stored']} stored, {one['events_answered']} with a reply."
                f" Orders cancelled twice: {one['cancelled_twice']}"
            ),
        ),
        (
            "At most one refund per order in the provider's list",
            not one["paid_twice"]
            and not one["paid_not_wanted"]
            and set(one["refunds"]) <= {"paid", "unresolved"}
            and one["paid_orders"] >= one["refunds"].get("paid", 0),
            (
                f"{one['paid_orders']} orders paid, {len(one['paid_twice'])} paid twice."
                f" Our own states: {states}"
            ),
        ),
        (
            "One approver succeeds, the other is told who decided",
            one["approvals"] == [303, 409] and one["second_was_told"],
            "one approved, the other saw who was first"
            if one["second_was_told"]
            else f"answers {one['approvals']}",
        ),
    ]


def passed(one: dict[str, Any]) -> bool:
    return all(good for _, good, _ in conditions(one))


def describe(fake: dict[str, Any] | None, real: dict[str, Any] | None) -> str:
    lines = [
        "# Load test",
        "",
        (
            "Written by `evals/load_test.py`, which explains the setup. Do not edit. The"
            " API, the worker and the client's unchanged `mock_payments.py` run as real"
            " processes on one laptop, with the production settings."
        ),
        "",
        "## 50 messages at once, with a scripted model",
        "",
        (
            "The model answers by script, but needs as long as the real one did in the"
            " [model test](model-test.md): median 1.8 seconds for a call, p95 4.0. So the"
            " run can be repeated, costs nothing, and does not measure the limits of"
            " OpenRouter."
        ),
        "",
        *_one_run(fake),
        "## 10 messages at once, with the real model",
        "",
        *_one_run(real),
    ]
    return "\n".join(lines).rstrip() + "\n"


def _one_run(one: dict[str, Any] | None) -> list[str]:
    if one is None:
        return ["Not run yet.", ""]
    when = datetime.fromisoformat(one["when"])
    lines = [
        (
            f"**{'Passed' if passed(one) else 'FAILED'}**, {when:%d %B %Y, %H:%M}."
            f" {one['requests']} requests at the same moment: {one['duplicates']} were"
            f" sent twice, {one['out_of_order']} came after a later message of the same"
            " customer. One second later two people approved the same refund. All the"
            f" time two staff pages asked for news every {PAGE_EVERY} seconds."
        ),
        "",
        "| Must be true | | Seen |",
        "|---|---|---|",
    ]
    for text, good, detail in conditions(one):
        lines.append(f"| {text} | {'yes' if good else '**NO**'} | {detail} |")
    lines += [
        "",
        "| Seconds | Requests | Median | p95 | Longest |",
        "|---|---|---|---|---|",
    ]
    for name, title in (
        ("webhook", "Webhook, with the reply"),
        ("pages", "Staff pages"),
        ("health", "`/health`"),
    ):
        times = one[name]
        lines.append(
            f"| {title} | {times['count']} | {times['median']} | {times['p95']}"
            f" | {times['longest']} |"
        )
    firsts = ", ".join(f"{n} `{status}`" for status, n in one["first_answers"].items())
    lines += [
        "",
        (
            f"First answers: {firsts}. `waiting` means that an action waited for the"
            " earlier message, and the customer was told so. `processing` means no reply"
            " within the webhook's time limit. Everything was finished"
            f" {one['seconds_until_all_paid']} seconds after the last answer, with all"
            " refunds. That time differs from run to run, because the provider refuses and"
            " delays payments at random, and we wait longer after each try."
            f" Cost: USD {one['cost_usd']:.4f}."
        ),
        "",
    ]
    return lines


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_until_healthy(api: str) -> None:
    end = datetime.now(UTC) + timedelta(seconds=30)
    while datetime.now(UTC) < end:
        try:
            if httpx.get(f"{api}/health", trust_env=False).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.2)
    raise RuntimeError("The API or the worker did not start")


if __name__ == "__main__":
    sys.exit(main())
