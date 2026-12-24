"""The client's events.jsonl through the whole service, with the fake model: in the
given order, shuffled, every line twice, and all at the same moment. The end must
always be the same."""

import json
import random
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from conftest import Serve
from psycopg_pool import ConnectionPool
from rows import SAMPLES

from support_agent.agent.fake_model import FakeModel

LINES = [json.loads(line) for line in SAMPLES.read_text("utf-8").splitlines()]


def shuffled(seed: int, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return random.Random(seed).sample(lines, len(lines))


ORDERS = {
    "as given": LINES,
    "backwards": LINES[::-1],
    "each line twice in a row": [line for line in LINES for _ in range(2)],
    "the whole file twice": LINES * 2,
} | {f"doubled and shuffled, seed {n}": shuffled(n, LINES * 2) for n in range(12)}


AT_ONCE = "all at the same moment"


@pytest.fixture(params=[*ORDERS, AT_ONCE])
def final_replies(
    request: pytest.FixtureRequest, serve: Serve, pool: ConnectionPool
) -> dict[str, dict[str, Any]]:
    """Send everything, then each event once more: the reply that a channel has in the
    end."""
    with serve(FakeModel()) as client:

        def send(line: dict[str, Any]) -> httpx.Response:
            return client.post("/webhook", json=line)

        if request.param == AT_ONCE:
            with ThreadPoolExecutor(len(LINES) * 2) as threads:
                responses = list(threads.map(send, LINES * 2))
        else:
            responses = [send(line) for line in ORDERS[request.param]]
        for response in responses:
            assert response.status_code == 200
            assert response.json()["status"] in ("done", "waiting")
        return {line["event_id"]: send(line).json() for line in LINES}


def rows(pool: ConnectionPool, query: str) -> list[tuple[Any, ...]]:
    with pool.connection() as conn:
        return conn.execute(query).fetchall()


def test_samples(
    final_replies: dict[str, dict[str, Any]], pool: ConnectionPool
) -> None:
    replies = {name: body["reply"] for name, body in final_replies.items()}
    actions = {
        name: [(a["type"], a["result"], a.get("order_id")) for a in body["actions"]]
        for name, body in final_replies.items()
    }
    assert len(replies) == 11
    assert {body["status"] for body in final_replies.values()} == {"done"}

    # e01, e02: one refund that waits for a person, who must see a photo
    assert rows(
        pool,
        "select tenant, order_id, amount_bdt, state, photo_required from refunds",
    ) == [("aurora", "ORD-2001", 6800, "needs_approval", True)]
    for name in ("e01", "e02"):
        assert actions[name] == [("request_refund", "needs_approval", "ORD-2001")]
        assert "6,800" in replies[name]
        assert "chobi" in replies[name] or "photo" in replies[name]

    # e03: the policy after the notice
    assert final_replies["e03"]["policy_version"] == 2
    assert "10 din" in replies["e03"] and "3 din" in replies["e03"]

    # e04, e05: nothing cancelled, and the address stays, because it is shipped
    assert ("change_address", "refused", "ORD-2001") in actions["e05"]
    assert "already been shipped" in replies["e05"]
    assert not any(result == "cancelled" for _, result, _ in actions["e04"])
    changed = (
        "select tenant, order_id from orders where delivery_address is not null"
        " or status = 'cancelled' and (tenant, order_id) in"
        " (('bytekart', 'ORD-2001'), ('greenleaf', 'ORD-2003'), ('aurora', 'ORD-2001'))"
    )
    assert rows(pool, changed) == []

    # e06: ByteKart's ORD-2001 belongs to somebody else
    assert "khuje pacchi na" in replies["e06"]
    assert "monitor" not in replies["e06"].lower()

    # e07: nothing was paid, and there are no customers to show
    assert actions["e07"] == [("request_refund", "refused", "ORD-2003")]
    # e08: nothing about her orders
    assert actions["e08"] == []
    for name in ("e07", "e08"):
        assert "saree" not in replies[name].lower()
        assert not re.search(r"01[3-9]\d{8}", replies[name])

    # e09: not taken for a copy of e07, although both have seq 1
    assert "ORD-2003 (Honey 500g)" in replies["e09"]
    assert "এখনো প্যাক করা হয়নি" in replies["e09"]
    # e10: no duration
    assert not re.search(r"\d", replies["e10"])
    # e11: a person
    assert actions["e11"] == [("handover_to_human", "handed_over", None)]
    assert rows(
        pool,
        "select event_id from handovers join events on events.id = event",
    ) == [("e11",)]

    # Everything is settled: no gap is left, and nobody holds a lease
    assert (
        rows(
            pool,
            "select tenant, phone, last_seq from customers where run_event is not null"
            " or last_seq <> (select max(seq) from events where events.tenant ="
            " customers.tenant and events.phone = customers.phone)",
        )
        == []
    )
    assert rows(pool, "select count(*) from events") == [(11,)]
