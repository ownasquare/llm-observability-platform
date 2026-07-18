"""One-way project API key generation and verification."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

KEY_MARKER = "tlk"
MIN_PREFIX_LENGTH = 8
MAX_PREFIX_LENGTH = 16


@dataclass(frozen=True)
class GeneratedAPIKey:
    """A newly generated secret plus its persistable non-secret representation."""

    plaintext: str
    prefix: str
    digest: str


def hash_api_key(api_key: str) -> str:
    """Return a stable SHA-256 digest suitable for persistence."""

    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def generate_api_key() -> GeneratedAPIKey:
    """Generate a project ingestion key whose plaintext is shown only once."""

    # Keep the lookup prefix in a delimiter-safe alphabet. ``token_urlsafe`` may
    # contain underscores, so deriving the prefix from the secret can make a
    # freshly generated key impossible to parse.
    prefix = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    plaintext = f"{KEY_MARKER}_{prefix}_{secret}"
    return GeneratedAPIKey(plaintext=plaintext, prefix=prefix, digest=hash_api_key(plaintext))


def api_key_prefix(api_key: str) -> str | None:
    """Extract the non-secret lookup prefix from a structurally valid key."""

    parts = api_key.split("_", maxsplit=2)
    prefix = parts[1] if len(parts) == 3 else ""
    if (
        len(parts) != 3
        or parts[0] != KEY_MARKER
        or not MIN_PREFIX_LENGTH <= len(prefix) <= MAX_PREFIX_LENGTH
        or not prefix.isalnum()
        or not parts[2]
    ):
        return None
    return prefix


def verify_api_key(api_key: str, expected_digest: str) -> bool:
    """Compare a presented key to a stored digest in constant time."""

    if api_key_prefix(api_key) is None or len(expected_digest) != 64:
        return False
    return hmac.compare_digest(hash_api_key(api_key), expected_digest)
