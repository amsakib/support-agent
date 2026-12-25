"""The real API in a process of its own, with a model that answers by script but needs
as long as the real one. Only for load_test.py: the application has no such hook.

Run: python load_api.py PORT fake|real
"""

import math
import random
import re
import sys
import time

import uvicorn

from support_agent.agent.fake_model import ScriptedModel, final
from support_agent.agent.models import (
    Conversation,
    FallbackModel,
    ModelTurn,
    create_model,
)
from support_agent.agent.rules_only import RulesOnlyModel
from support_agent.api import create_app
from support_agent.config import load_settings

# One call of the main model in reports/model-test.md: median 1.8 s, p95 4.0 s. Times
# like these follow a log-normal curve: most are short, and a few are very long
MEDIAN = 1.8
P95 = 4.0
SPREAD = math.log(P95 / MEDIAN) / 1.645


class SlowModel(ScriptedModel):
    """Cancels what the customer names, and otherwise shows the order."""

    name = "scripted, with the delays of the real one"

    def __init__(self) -> None:
        super().__init__([])

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        time.sleep(random.lognormvariate(math.log(MEDIAN), SPREAD))
        text = " ".join(conversation.messages)
        cancel = re.findall(r"cancel (ORD-\d+)", text)
        script = [("cancel_order", {"order_id": order}) for order in cancel]
        orders = [] if cancel else re.findall(r"ORD-\d+", text)
        answer = final("en", show_orders=orders)
        return self._play([*(script or [("find_my_orders", {})]), answer], conversation)


if __name__ == "__main__":
    port, model = sys.argv[1:]
    settings = load_settings()
    slow = FallbackModel(  # in the same order as the live service
        SlowModel(),
        SlowModel(),
        RulesOnlyModel(),
        timeout=settings.model_timeout_seconds,
    )
    chosen = create_model(settings) if model == "real" else slow
    uvicorn.run(
        create_app(settings, chosen),
        host="127.0.0.1",
        port=int(port),
        log_level="warning",
    )
