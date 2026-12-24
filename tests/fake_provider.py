"""A payment provider that misbehaves on command.

The real mock fails at random and takes 12 seconds to be slow. This one follows a
script, so a test decides what happens to each call. Its rules are the same: an
error comes before the key is looked at, and one key pays once.
"""

import json
import threading
import uuid
from enum import Enum, auto
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self
from urllib.parse import parse_qsl, urlparse


class Step(Enum):
    ANSWER = auto()  # do the work and answer normally
    HOLD = auto()  # do the work, then keep the caller waiting
    DROP = auto()  # do the work, then close the connection without an answer
    GARBLE = auto()  # do the work, then answer 200 with something unreadable
    HIDE = auto()  # only for a GET: say "no refunds", as if a payment is not listed yet


class FakeProvider:
    """Use it as a context manager. A number in a script is an error status: the
    call does nothing and gets that status. An empty script means ANSWER."""

    def __init__(self) -> None:
        self.send_script: list[Step | int] = []  # one entry for each POST /refund
        self.find_script: list[Step | int] = []  # one entry for each GET /refunds
        self.refunds: list[dict] = []  # the money that moved
        self.sent: list[tuple[str | None, dict]] = []  # key and body of each POST
        self.finds = 0
        self.money_moved = threading.Event()

        self._keys: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._release = threading.Event()  # ends every HOLD
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def __enter__(self) -> Self:
        # The default looks for a shutdown only twice a second, which every test pays
        serve = threading.Thread(
            target=self._server.serve_forever, args=[0.01], daemon=True
        )
        serve.start()
        return self

    def release(self) -> None:
        """Let every HOLD answer now."""
        self._release.set()

    def __exit__(self, *_: object) -> None:
        self.release()
        self._server.shutdown()
        self._server.server_close()

    def _send(self, key: str | None, body: dict) -> tuple[Step | int, dict]:
        with self._lock:
            self.sent.append((key, body))
            step = self.send_script.pop(0) if self.send_script else Step.ANSWER
            if isinstance(step, int):
                return step, {"error": "scripted"}
            if key in self._keys:
                paid = self._keys[key]
                if any(paid[name] != body[name] for name in body):
                    return 409, {"error": "key reused with different body"}
                return step, paid
            refund = body | {"refund_id": uuid.uuid4().hex}
            self.refunds.append(refund)
            if key:
                self._keys[key] = refund
        self.money_moved.set()
        return step, refund

    def _find(self, query: dict[str, str]) -> tuple[Step | int, dict]:
        with self._lock:
            self.finds += 1
            step = self.find_script.pop(0) if self.find_script else Step.ANSWER
            if isinstance(step, int):
                return step, {"error": "scripted"}
            found = [
                refund
                for refund in self.refunds
                if step is not Step.HIDE
                and all(refund.get(name) == value for name, value in query.items())
            ]
        return step, {"refunds": found}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(length))
                self._reply(*provider._send(self.headers["Idempotency-Key"], body))

            def do_GET(self) -> None:
                query = dict(parse_qsl(urlparse(self.path).query))
                self._reply(*provider._find(query))

            def _reply(self, step: Step | int, body: dict) -> None:
                if step is Step.DROP:
                    return
                if step is Step.HOLD:
                    provider._release.wait()
                data = b"<html>" if step is Step.GARBLE else json.dumps(body).encode()
                try:
                    self.send_response(step if isinstance(step, int) else 200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the caller gave up, or was killed

            def log_message(self, *_: object) -> None:
                pass

        return Handler
