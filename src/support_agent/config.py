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


def load_settings(environment: Mapping[str, str] = os.environ) -> Settings:
    """There are no default values: a server that forgot a setting must stop, not
    quietly use a laptop's database."""
    required = ("DATABASE_URL", "PAYMENT_URL")
    missing = [name for name in required if not environment.get(name)]
    if missing:
        raise RuntimeError(f"Missing settings: {', '.join(missing)}. See .env.example")
    return Settings(
        database_url=environment["DATABASE_URL"],
        payment_url=environment["PAYMENT_URL"],
    )
