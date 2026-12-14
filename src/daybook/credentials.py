"""The Claude API key, kept by ``keyring`` in the system's credential store
(Credential Manager on Windows, Keychain on macOS)."""

from __future__ import annotations

import contextlib

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "Daybook"
USERNAME = "anthropic_api_key"


def get_api_key() -> str | None:
    try:
        return keyring.get_password(SERVICE, USERNAME) or None
    except KeyringError:
        return None


def set_api_key(key: str) -> None:
    keyring.set_password(SERVICE, USERNAME, key.strip())


def clear_api_key() -> None:
    with contextlib.suppress(PasswordDeleteError):
        keyring.delete_password(SERVICE, USERNAME)


def describe_key(key: str | None) -> str | None:
    """A safe-to-show hint like 'sk-ant-…7f3Q', never the key itself."""
    if not key:
        return None
    return f"{key[:7]}…{key[-4:]}" if len(key) > 12 else "set"
