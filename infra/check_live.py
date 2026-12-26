"""Does the live site run this version, and does it answer a customer?

Run: python3 infra/check_live.py https://support-agent.amsakib.com VERSION

The release workflow asks this after every deploy. The question never changes an order.
Its event ID is always the same, so the site answers with the reply it has saved, and no
model is paid. It shows that the webhook and the database work with the new version. Only
the first time, and after a demo reset, does the model answer.

Only Python's own library, so it needs no installation. Exit code 1 when something is
wrong, and then the workflow brings back the version before.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

# An order of the client's export that no sample and no evaluation case uses
BRAND, PHONE, ORDER = "greenleaf", "+8801742301241", "ORD-1001"
SENT_AT = "2026-12-26T12:00:00+06:00"
SHIPPED = "shipped and on its way"
TRIES = 3


def main(site: str, version: str) -> int:
    for number in range(TRIES):
        if number:
            time.sleep(10)
        problem = find_problem(site, version, number + 1)
        if problem is None:
            print(f"{site} runs {version} and answers a customer")
            return 0
        print(f"Try {number + 1} of {TRIES}: {problem}")
    return 1


def find_problem(site: str, version: str, number: int) -> str | None:
    try:
        health = ask(f"{site}/health")
        if (health["status"], health["version"]) != ("ok", version):
            return f"/health says {health}, not ok with {version}"
        answer = ask(
            f"{site}/webhook",
            {
                # One for each try: a bad reply is saved too, and must not come back
                "event_id": f"release-check-{number}",
                "tenant": BRAND,
                "from": PHONE,
                "seq": 1,  # always: no message is missing before it
                "sent_at": SENT_AT,
                "text": f"Where is my order {ORDER}?",
            },
        )
    except (OSError, ValueError, KeyError) as error:
        return f"no usable answer: {error}"
    reply = answer.get("reply") or ""
    # Code writes these words, from the database, when the model asked for the order
    good = answer.get("status") == "done" and SHIPPED in reply
    if not good or answer.get("actions"):
        return f"the question got {answer}"
    return None


def ask(address: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        address,
        data=json.dumps(body).encode() if body else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=40) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        raise ValueError(f"{address} answered {error.code}") from error


if __name__ == "__main__":
    sys.exit(main(sys.argv[1].rstrip("/"), sys.argv[2]))
