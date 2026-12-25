"""The last one to ask, when no model answers. It is not a model, only a few words.

It does one thing: show the status of an order whose ID is in the message. For anything
else it gives up, and then a person gets the message.

It does not look for words like "cancel". Such a list is never complete, and "pls cansel
ORD-1005" would get a status and no help. It is the other way round: it answers only
when it knows every single word.
"""

from support_agent.agent.models import (
    FINAL_ANSWER,
    Conversation,
    FinalAnswer,
    ModelFailed,
    ModelTurn,
)
from support_agent.agent.order_choice import (
    mentioned_order_ids,
    words_beside_order_ids,
)
from support_agent.messages.replies import guess_language

# One of these must be there. An ID alone may be the answer to "which order do you want
# to cancel?"
STATUS_WORDS = words_beside_order_ids(
    """
    status where when track
    kobe kokhon kothay kothai koi obostha
    কবে কখন কোথায় অবস্থা স্ট্যাটাস
    """
)
HARMLESS_WORDS = words_beside_order_ids(
    """
    what what's is the my of for order will it i get arrive come be delivered now
    please pls hi hello
    amar er ta ki asbe ashbe pabo ekhon bhai vai ache
    আমার এর টা কি কী আসবে পাব পাবো এখন ভাই আছে অর্ডার অর্ডারটা অর্ডারটি অর্ডারের প্লিজ
    """
)


class RulesOnlyModel:
    name = "rules"
    prompt_version = "none"

    def next_turn(self, conversation: Conversation) -> ModelTurn:
        text = "\n".join(conversation.messages)
        orders = sorted(mentioned_order_ids(text))
        words = words_beside_order_ids(text)
        only_looked = all(
            step["tool"] == "find_my_orders" for step in conversation.steps
        )
        asks_for_status = words & STATUS_WORDS and words <= (
            STATUS_WORDS | HARMLESS_WORDS
        )
        if not (orders and asks_for_status and only_looked):
            raise ModelFailed("error", "this needs a person")
        answer = FinalAnswer(language=guess_language(text), show_orders=orders)
        return ModelTurn(
            FINAL_ANSWER, answer.model_dump(), self.name, self.prompt_version
        )
