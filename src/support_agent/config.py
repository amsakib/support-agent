"""Settings from the environment. `.env.example` lists them all."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

# The client's rule: above this a human decides. Not a setting, because changing it
# is a decision about money and belongs in a reviewed commit.
AUTOMATIC_REFUND_LIMIT_BDT = 2000


@dataclass(frozen=True)
class Settings:
    # Holds a password, so it is left out when the settings are printed or logged.
    database_url: str = field(repr=False)
    payment_url: str
    version: str = "dev"  # shown by /health. A deploy sets the commit
    fake_model: bool = False  # scripted answers instead of a model, for tests and demos
    openrouter_api_key: str = field(default="", repr=False)
    langfuse_public_key: str = ""  # without the two keys there are no traces
    langfuse_secret_key: str = field(default="", repr=False)
    langfuse_base_url: str = "https://cloud.langfuse.com"
    # Signs the cookies of the staff pages. Without it there are no staff pages
    session_secret: str = field(default="", repr=False)
    # Shared with the channel, which signs every message with it. Without it the webhook
    # believes everybody, which is only right for a demo with invented data
    webhook_secret: str = field(default="", repr=False)

    demo_mode: bool = False  # the test chat, where staff write as a customer

    # New messages in one minute. Above it the webhook answers 429 and saves nothing
    sender_limit_per_minute: int = 10
    total_limit_per_minute: int = 100

    # When the dashboard shows an alert. First guesses, to be changed with experience
    alert_approval_hours: int = 4  # a refund that waits longer for a person
    alert_fallback_percent: int = 10  # of the messages, when the main model fails more

    # In seconds. The defaults are the design's, so a server need not set them. Tests
    # use fractions of a second.
    payment_timeout_seconds: float = 15  # the provider's slow answers take 12
    payment_check_timeout_seconds: float = 5
    refund_lease_seconds: float = 60  # how long one worker owns a refund
    refund_first_wait_seconds: float = 1  # doubles after each attempt, up to:
    refund_longest_wait_seconds: float = 30

    # From measured speeds: 95% of the calls to the main model take less than 6.1
    # seconds, and to the fallback less than 2.1
    model_timeout_seconds: float = 8  # one call. Then the fallback is asked
    run_limit_seconds: float = 20  # no call to a model goes on after this
    webhook_limit_seconds: float = 25  # then the answer is `processing`
    run_lease_seconds: float = 30  # renewed before every step of a run
    held_message_seconds: float = 60  # how long an action waits for a missing message
    alert_check_seconds: float = 60  # between two looks at the numbers

    def __post_init__(self) -> None:
        for name in ("session_secret", "webhook_secret"):
            if 0 < len(getattr(self, name)) < 32:
                raise RuntimeError(
                    f"{name.upper()} is too short. Use 32 characters or more"
                )
        # The client's incident: a 30 second lock around a 41 second call. A second
        # worker took over while the first was still working, and paid again.
        calls = self.payment_check_timeout_seconds + self.payment_timeout_seconds
        if self.refund_lease_seconds <= calls:
            raise RuntimeError(
                f"REFUND_LEASE_SECONDS must be more than {calls:g}: one check and one"
                " payment call have to fit in it"
            )
        # The same for messages. One step asks the main model and then the fallback,
        # and the lease is renewed only before it
        calls = 2 * self.model_timeout_seconds
        if self.run_lease_seconds <= calls:
            raise RuntimeError(
                f"RUN_LEASE_SECONDS must be more than {calls:g}: a call to the main"
                " model and one to the fallback have to fit in it"
            )

    @property
    def worker_silent_seconds(self) -> float:
        """After this, /health calls the worker dead. It does one job at a time and
        says "still alive" between two of them, so this is its longest job and a
        margin."""
        connecting = 2 * 5
        refund = self.payment_check_timeout_seconds + self.payment_timeout_seconds
        return max(refund + connecting, self.run_limit_seconds) + 15


OPTIONAL_NUMBERS = (
    "SENDER_LIMIT_PER_MINUTE",
    "TOTAL_LIMIT_PER_MINUTE",
    "ALERT_APPROVAL_HOURS",
    "ALERT_FALLBACK_PERCENT",
)

OPTIONAL_SECONDS = (
    "PAYMENT_TIMEOUT_SECONDS",
    "PAYMENT_CHECK_TIMEOUT_SECONDS",
    "REFUND_LEASE_SECONDS",
    "REFUND_FIRST_WAIT_SECONDS",
    "REFUND_LONGEST_WAIT_SECONDS",
    "MODEL_TIMEOUT_SECONDS",
    "RUN_LIMIT_SECONDS",
    "WEBHOOK_LIMIT_SECONDS",
    "RUN_LEASE_SECONDS",
    "HELD_MESSAGE_SECONDS",
    "ALERT_CHECK_SECONDS",
)


def load_settings(environment: Mapping[str, str] = os.environ) -> Settings:
    """Addresses have no default values: a server that forgot one must stop, not
    quietly use a laptop's database."""
    required = ("DATABASE_URL", "PAYMENT_URL")
    missing = [name for name in required if not environment.get(name)]
    if missing:
        raise RuntimeError(f"Missing settings: {', '.join(missing)}. See .env.example")
    seconds = {
        name.lower(): float(environment[name])
        for name in OPTIONAL_SECONDS
        if environment.get(name)
    }
    numbers = {
        name.lower(): int(environment[name])
        for name in OPTIONAL_NUMBERS
        if environment.get(name)
    }
    return Settings(
        database_url=environment["DATABASE_URL"],
        payment_url=environment["PAYMENT_URL"],
        version=environment.get("APP_VERSION") or "dev",
        fake_model=environment.get("FAKE_MODEL") == "1",
        openrouter_api_key=environment.get("OPENROUTER_API_KEY") or "",
        langfuse_public_key=environment.get("LANGFUSE_PUBLIC_KEY") or "",
        langfuse_secret_key=environment.get("LANGFUSE_SECRET_KEY") or "",
        langfuse_base_url=environment.get("LANGFUSE_BASE_URL")
        or Settings.langfuse_base_url,
        session_secret=environment.get("SESSION_SECRET") or "",
        webhook_secret=environment.get("WEBHOOK_SECRET") or "",
        demo_mode=environment.get("DEMO_MODE") == "1",
        **seconds,
        **numbers,
    )
