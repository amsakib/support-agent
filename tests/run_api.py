"""The real API in a process of its own, for tests that kill it.

`stuck` gives it a model that never answers. The production code has no hooks for that.

Run: python run_api.py PORT fake|stuck
"""

import sys
import time

import uvicorn

from support_agent.agent.fake_model import ScriptedModel
from support_agent.agent.models import (
    Conversation,
    FallbackModel,
    ModelTurn,
    create_model,
)
from support_agent.api import create_app
from support_agent.config import load_settings


class StuckModel(ScriptedModel):
    def next_turn(self, conversation: Conversation) -> ModelTurn:
        time.sleep(600)
        raise AssertionError("unreachable")


if __name__ == "__main__":
    port, model = sys.argv[1:]
    settings = load_settings()
    stuck = FallbackModel(StuckModel([]), timeout=600)
    chosen = stuck if model == "stuck" else create_model(settings)
    uvicorn.run(
        create_app(settings, chosen),
        host="127.0.0.1",
        port=int(port),
        log_level="warning",
    )
