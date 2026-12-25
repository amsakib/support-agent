"""100 refunds, four workers, the client's real mock, and one worker killed on the way.

It uses a database and a provider process of its own, so it changes nothing in the
local app, and every run starts empty. The workers have the production settings, so
it takes a few minutes: a fifth of the calls take 12 seconds, and the killed
worker's refund waits for its 60 second lease.

Run: uv run --env-file .env python scripts/refund_soak.py reports/refund-soak.md
"""

import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from support_agent.config import load_settings
from support_agent.db.migrate import migrate
from support_agent.orders import report
from support_agent.orders.store import load_orders
from support_agent.refunds import states

ROOT = Path(__file__).parents[1]
DATABASE = "support_agent_soak"  # deleted and created again by every run
REFUNDS = 100
WORKERS = 4
GIVE_UP_AFTER = 600  # seconds
BANGLADESH = timezone(timedelta(hours=6))

SENDING = re.compile(r"refund (\d+) \(.*\): sending, attempt")


@dataclass
class Worker:
    process: subprocess.Popen
    log: Path

    def refund_in_a_slow_call(self) -> int | None:
        """The refund this worker has been waiting on for more than two seconds."""
        lines = self.log.read_text().splitlines()
        sending = SENDING.search(lines[-1]) if lines else None
        silent_for = time.time() - self.log.stat().st_mtime
        return int(sending[1]) if sending and silent_for > 2 else None


def main(output: Path) -> int:
    settings = load_settings()
    url = make_conninfo(settings.database_url, dbname=DATABASE)
    with psycopg.connect(settings.database_url, autocommit=True) as admin:
        admin.execute(f"drop database if exists {DATABASE} with (force)")
        admin.execute(f"create database {DATABASE}")
    migrate(url)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    provider_url = f"http://127.0.0.1:{port}"
    processes: list[subprocess.Popen] = []
    try:
        processes.append(
            subprocess.Popen(
                [sys.executable, ROOT / "data-pack" / "mock_payments.py"],
                env=os.environ | {"PORT": str(port)},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        wait_for_provider(provider_url)
        with tempfile.TemporaryDirectory() as logs:
            environment = os.environ | {
                "DATABASE_URL": url,
                "PAYMENT_URL": provider_url,
                "FAKE_MODEL": "1",  # the workers need one, but no message arrives
            }
            return soak(url, provider_url, environment, Path(logs), processes, output)
    finally:
        for process in processes:
            process.kill()
            process.wait()


def wait_for_provider(url: str) -> None:
    for _ in range(100):
        try:
            httpx.get(f"{url}/refunds", trust_env=False)
            return
        except httpx.TransportError:
            time.sleep(0.1)
    raise RuntimeError("The payment provider did not start")


def soak(
    url: str,
    provider_url: str,
    environment: dict[str, str],
    logs: Path,
    processes: list[subprocess.Popen],
    output: Path,
) -> int:
    def start_worker(number: int) -> Worker:
        log = logs / f"worker-{number}.log"
        with log.open("w") as file:
            process = subprocess.Popen(
                [sys.executable, "-m", "support_agent.worker"],
                env=environment,
                stdout=file,
                stderr=file,
            )
        processes.append(process)
        return Worker(process, log)

    with psycopg.connect(url, autocommit=True) as conn:
        add_approved_refunds(conn)
        started = time.monotonic()
        workers = [start_worker(number) for number in range(WORKERS)]
        killed_refund: int | None = None

        while open_refunds := count_open(conn):
            if time.monotonic() - started > GIVE_UP_AFTER:
                print(f"Gave up: {open_refunds} refunds are still open")
                break
            for worker in workers:
                if killed_refund is None:
                    refund = worker.refund_in_a_slow_call()
                    if refund is not None:
                        worker.process.kill()  # SIGKILL
                        worker.process.wait()
                        killed_refund = refund
                        workers.remove(worker)
                        workers.append(start_worker(WORKERS))
                        print(f"Killed a worker while it was sending refund {refund}")
                        break
                elif worker.process.poll() is not None:
                    raise RuntimeError(f"A worker stopped:\n{worker.log.read_text()}")
            time.sleep(0.2)
        seconds = time.monotonic() - started

        for worker in workers:
            worker.process.send_signal(signal.SIGTERM)
        for worker in workers:
            worker.process.wait(timeout=30)

        paid = httpx.get(f"{provider_url}/refunds", trust_env=False).json()["refunds"]
        text, ok = describe(conn, paid, killed_refund, seconds)
    output.write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok else 1


def add_approved_refunds(conn: psycopg.Connection) -> None:
    """Real orders without a hold. Whether a policy allows the refund does not
    matter here: this run is about sending."""
    orders = report.load(ROOT / "data-pack" / "orders.csv").orders
    load_orders(conn, orders)
    chosen = [order for order in orders if order.total_bdt and not order.holds]
    for order in chosen[:REFUNDS]:
        [event] = conn.execute(
            "insert into events (tenant, event_id, phone, seq, sent_at, body, state)"
            " values (%s, %s, %s, 1, now(), 'soak run', 'done') returning id",
            [order.tenant, f"soak-{order.order_id}", order.phone],
        ).fetchone()
        refund = states.create_refund(
            conn,
            order,
            reason="soak run",
            event=event,
            policy_version=1,
            automatic=True,
            photo_required=False,
        )
        if refund.state == states.State.NEEDS_APPROVAL:
            states.approve(
                conn,
                refund.id,
                by="soak run",
                tenants=[order.tenant],
                photo_confirmed=False,
                # One message for each order, and a customer can have several orders.
                # This run is about sending, so it says that all of them were seen
                seen_messages=conn.execute(
                    "select count(*) from events where tenant = %s and phone = %s",
                    [order.tenant, order.phone],
                ).fetchone()[0],
            )


def count_open(conn: psycopg.Connection) -> int:
    return conn.execute(
        "select count(*) from refunds where state not in ('paid', 'unresolved')"
    ).fetchone()[0]


def describe(
    conn: psycopg.Connection,
    provider_refunds: list[dict],
    killed_refund: int | None,
    seconds: float,
) -> tuple[str, bool]:
    ours = conn.execute(
        "select tenant, order_id, amount_bdt, state, provider_refund_id from refunds"
    ).fetchall()
    final_states = Counter(state for *_, state, _ in ours)
    attempts = dict(
        conn.execute(
            "select outcome, count(*) from refund_attempts group by 1 order by 1"
        ).fetchall()
    )

    per_order = Counter((r["tenant"], r["order_id"]) for r in provider_refunds)
    twice = sorted(order for order, count in per_order.items() if count > 1)
    we_say = {
        (tenant, order, amount, provider_id)
        for tenant, order, amount, state, provider_id in ours
        if state == "paid"
    }
    provider_says = {
        (r["tenant"], r["order_id"], r["amount_bdt"], r["refund_id"])
        for r in provider_refunds
    }
    differences = len(we_say ^ provider_says)
    finished = final_states["paid"] + final_states["unresolved"]
    ok = (
        finished == REFUNDS
        and not twice
        and differences == 0
        and killed_refund is not None
    )

    lines = [
        "# Refund soak run",
        "",
        "Made by `scripts/refund_soak.py`, which explains the setup. Do not edit.",
        "",
        (
            f"**{'Passed' if ok else 'FAILED'}**, {datetime.now(BANGLADESH):%d %B %Y}."
            f" {REFUNDS} approved refunds, {WORKERS} workers with production settings, the"
            " client's unchanged `mock_payments.py`, one worker killed with `SIGKILL`"
            f" during a call. {seconds:.0f} seconds."
        ),
        "",
        "| Check | Result |",
        "|---|---|",
        f"| Refunds `paid` | {final_states['paid']} |",
        f"| Refunds `unresolved`, for a human | {final_states['unresolved']} |",
        f"| Refunds not finished | {len(ours) - finished} |",
        f"| **Orders refunded twice at the provider** | **{len(twice)}** |",
        f"| Paid refunds that differ from the provider's list | {differences} |",
        "",
        *(f"- Twice: {tenant} {order}" for tenant, order in twice),
        "## Calls to the provider",
        "",
        "| Outcome | Calls |",
        "|---|---|",
        *(f"| `{outcome}` | {count} |" for outcome, count in attempts.items()),
        "",
        "## The killed worker",
        "",
        *describe_killed(conn, killed_refund, provider_refunds),
        "",
    ]
    return "\n".join(lines), ok


def describe_killed(
    conn: psycopg.Connection, refund_id: int | None, provider_refunds: list[dict]
) -> list[str]:
    if refund_id is None:
        return ["No worker was killed, so this run proves nothing about a crash."]
    tenant, order_id, state = conn.execute(
        "select tenant, order_id, state from refunds where id = %s", [refund_id]
    ).fetchone()
    [attempts] = conn.execute(
        "select string_agg('`' || outcome || '`', ', ' order by id)"
        " from refund_attempts where refund_id = %s",
        [refund_id],
    ).fetchone()
    [why] = conn.execute(
        "select inputs ->> 'why' from audit_log where refund_id = %s"
        " and actor_type = 'worker' order by id desc limit 1",
        [refund_id],
    ).fetchone() or ["not finished"]
    count = sum(
        (r["tenant"], r["order_id"]) == (tenant, order_id) for r in provider_refunds
    )
    return [
        f"It was killed while it waited for the answer about {tenant} {order_id}.",
        "",
        f"- Attempts: {attempts}. `started` is the call whose answer nobody saved.",
        f"- After the lease another worker took over. End state: `{state}` ({why}).",
        f"- Refunds for this order at the provider: {count}.",
    ]


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
