"""The background process. It sends approved refunds, one at a time.

It keeps nothing in memory between two refunds, so it can be killed at any moment.
More than one may run. An unexpected error ends the process and Docker starts it
again; the lease keeps the refund safe until then.

Run: uv run --env-file .env python -m support_agent.worker
"""

import logging
import signal
import time

from psycopg_pool import ConnectionPool

from support_agent.config import Settings, load_settings
from support_agent.db.pool import create_pool
from support_agent.refunds.payments import PaymentClient
from support_agent.refunds.sending import send_one

IDLE_SECONDS = 1

log = logging.getLogger(__name__)


class StopSignal:
    """Remembers that Docker asked us to stop. The refund in progress is finished
    first, because the loop looks at `received` only between two refunds.

    A plain flag and not a threading.Event: the handler interrupts this same thread,
    and an Event has a lock that the interrupted code may be holding."""

    def __init__(self) -> None:
        self.received = False
        signal.signal(signal.SIGTERM, self._receive)
        signal.signal(signal.SIGINT, self._receive)

    def _receive(self, *_: object) -> None:
        self.received = True


def run(settings: Settings, stop: StopSignal) -> None:
    client = PaymentClient(
        settings.payment_url,
        send_timeout=settings.payment_timeout_seconds,
        find_timeout=settings.payment_check_timeout_seconds,
    )
    with create_pool(settings.database_url, max_size=2) as pool:
        log.info("worker started")
        while not stop.received:
            still_alive(pool)
            if not send_one(pool, client, settings):
                time.sleep(IDLE_SECONDS)
    log.info("worker stopped")


def still_alive(pool: ConnectionPool) -> None:
    """For /health. Up to about 30 seconds old while a slow refund is being sent."""
    with pool.connection() as conn:
        conn.execute(
            "insert into worker_status (name, seen_at) values ('worker', now())"
            " on conflict (name) do update set seen_at = excluded.seen_at"
        )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # a line for every call
    run(load_settings(), StopSignal())
