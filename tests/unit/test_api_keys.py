from __future__ import annotations

import string

from traceledger.auth.api_keys import api_key_prefix, generate_api_key, hash_api_key, verify_api_key


def test_generated_key_has_separate_prefix_and_digest() -> None:
    generated = generate_api_key()

    assert generated.plaintext.startswith(f"tlk_{generated.prefix}_")
    assert generated.plaintext not in generated.digest
    assert generated.digest == hash_api_key(generated.plaintext)
    assert api_key_prefix(generated.plaintext) == generated.prefix
    assert len(generated.prefix) == 16
    assert set(generated.prefix) <= set(string.hexdigits.lower())


def test_verification_accepts_only_the_original_key() -> None:
    generated = generate_api_key()

    assert verify_api_key(generated.plaintext, generated.digest) is True
    assert verify_api_key(f"{generated.plaintext}x", generated.digest) is False


def test_malformed_keys_fail_closed() -> None:
    assert api_key_prefix("plain-secret") is None
    assert api_key_prefix("tlk_bad_prefix_secret") is None
    assert verify_api_key("plain-secret", "0" * 64) is False
    assert verify_api_key("tlk_12345678_secret", "short") is False
