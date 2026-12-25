"""The audit log: who decided what, from which facts.

Call `record` in the same transaction as the change it describes. Then there is no
change without a row, and no row about a change that was rolled back.
"""

from typing import Any, Literal

import psycopg
from psycopg.types.json import Jsonb


def record(
    conn: psycopg.Connection,
    *,
    tenant: str,
    actor_type: Literal["code", "model", "approver", "worker"],
    actor: str,  # rule name, model ID or person
    decision: str,
    inputs: dict[str, Any],
    event: int | None = None,
    refund_id: int | None = None,
    policy_version: int | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> None:
    conn.execute(
        "insert into audit_log (tenant, event, refund_id, actor_type, actor,"
        " decision, inputs, policy_version, model, prompt_version)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            tenant,
            event,
            refund_id,
            actor_type,
            actor,
            decision,
            Jsonb(inputs),
            policy_version,
            model,
            prompt_version,
        ],
    )


def last_inputs(conn: psycopg.Connection, refund_id: int) -> dict[str, Any]:
    """The facts behind the last change of a refund."""
    row = conn.execute(
        "select inputs from audit_log where refund_id = %s order by id desc limit 1",
        [refund_id],
    ).fetchone()
    return row[0] if row else {}
