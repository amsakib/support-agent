"""Did the channel send this request, or somebody who only knows our address?

The channel and we share a secret. The channel signs the exact bytes of the body with it
(HMAC-SHA256) and sends the result in a header. Without the secret nobody can sign, and
a changed body no longer fits its signature.

There is no time in it, so an old request can be sent again. That does nothing: the
event is known, and only its saved reply comes back.
"""

import hashlib
import hmac

HEADER = "X-Signature-256"
PREFIX = "sha256="


def sign(secret: str, body: bytes) -> str:
    """The value of the header, for whoever sends: the channel, or a test."""
    return PREFIX + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def is_valid(secret: str, body: bytes, header: str | None) -> bool:
    if header is None:
        return False
    # Not `==`: it stops at the first wrong character, so its speed tells an attacker
    # how much was right. As bytes, because text with other than ASCII letters raises
    return hmac.compare_digest(sign(secret, body).encode(), header.encode())
