"""Seam 2: credential protection (ciphertext only, rotation, no token in repr or errors)."""

import datetime as dt

import pytest
from cryptography.fernet import Fernet

from agentflow_integrations import CredentialCipher, CredentialError, TokenSet

NOW = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)


def tokens() -> TokenSet:
    return TokenSet(
        access_token="ya29.SECRET-ACCESS",
        refresh_token="1//SECRET-REFRESH",
        expires_at=NOW + dt.timedelta(hours=1),
        scopes=("https://www.googleapis.com/auth/gmail.readonly",),
    )


def key() -> str:
    return Fernet.generate_key().decode()


def test_sealed_credentials_contain_no_plaintext_token() -> None:
    cipher = CredentialCipher.from_setting(f"k1:{key()}")

    sealed = cipher.seal(tokens())

    assert sealed.key_id == "k1"
    assert b"SECRET-ACCESS" not in sealed.ciphertext
    assert b"SECRET-REFRESH" not in sealed.ciphertext


def test_unsealing_returns_the_original_tokens() -> None:
    cipher = CredentialCipher.from_setting(f"k1:{key()}")

    restored = cipher.unseal(cipher.seal(tokens()))

    assert restored == tokens()


def test_old_ciphertext_stays_readable_after_key_rotation() -> None:
    old = f"k1:{key()}"
    sealed = CredentialCipher.from_setting(old).seal(tokens())

    rotated = CredentialCipher.from_setting(f"k2:{key()},{old}")

    assert rotated.active_key_id == "k2"
    assert rotated.unseal(sealed) == tokens()
    assert rotated.seal(tokens()).key_id == "k2"


def test_unknown_key_id_and_tampered_ciphertext_are_rejected_without_leaking() -> None:
    cipher = CredentialCipher.from_setting(f"k1:{key()}")
    sealed = cipher.seal(tokens())

    with pytest.raises(CredentialError):
        CredentialCipher.from_setting(f"other:{key()}").unseal(sealed)
    with pytest.raises(CredentialError) as tampered:
        cipher.unseal(type(sealed)(ciphertext=sealed.ciphertext[:-4] + b"AAAA", key_id="k1"))

    assert "SECRET" not in str(tampered.value)


def test_missing_or_malformed_key_configuration_fails_closed() -> None:
    for bad in ("", "no-colon", "k1:not-a-fernet-key"):
        with pytest.raises(CredentialError):
            CredentialCipher.from_setting(bad)


def test_token_set_repr_never_shows_a_token() -> None:
    text = repr(tokens()) + str(tokens())

    assert "SECRET" not in text


def test_expiry_is_judged_with_a_safety_margin() -> None:
    t = tokens()

    assert not t.is_expired(NOW)
    assert t.is_expired(NOW + dt.timedelta(minutes=59, seconds=30))
