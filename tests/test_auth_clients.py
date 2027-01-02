"""Client credentials (spec 017 US3, research R6, data-model.md ClientCredential)."""

from __future__ import annotations

import hmac
from typing import Any

import pytest

from openrag.auth.clients import ClientAuthenticator
from openrag.auth.errors import AuthError, AuthSetupError
from openrag.core.config import ClientCredential

SUPPORT = "support-secret-0123456789abcdefghijklmnop"
ADMIN = "admin-secret-0123456789abcdefghijklmnopqrs"


def clients(*specs: dict[str, Any]) -> list[ClientCredential]:
    return [ClientCredential.model_validate(s) for s in specs]


CONFIGURED = clients(
    {"name": "support-bot", "secret_ref": "SUPPORT_SECRET", "groups": ["support"]},
    {"name": "ops", "secret_ref": "ADMIN_SECRET", "admin": True},
)
ENV = {"SUPPORT_SECRET": SUPPORT, "ADMIN_SECRET": ADMIN}


def test_matching_secret_gives_the_client_identity() -> None:
    auth = ClientAuthenticator(CONFIGURED, ENV)
    who = auth.authenticate(SUPPORT)
    assert who.user_id == "client:support-bot"
    assert who.groups == {"support"}
    assert (who.admin, who.method) == (False, "client")
    ops = auth.authenticate(ADMIN)
    assert (ops.user_id, ops.admin) == ("client:ops", True)


@pytest.mark.parametrize("value", ["wrong", SUPPORT + "x", SUPPORT[:-1], SUPPORT.upper(), ""])
def test_wrong_secret_is_refused(value: str) -> None:
    with pytest.raises(AuthError) as exc:
        ClientAuthenticator(CONFIGURED, ENV).authenticate(value)
    assert exc.value.reason == "Unknown client credential"


def test_every_client_is_compared_no_early_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    real = hmac.compare_digest

    def counting(a: bytes, b: bytes) -> bool:
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", counting)
    auth = ClientAuthenticator(CONFIGURED, ENV)
    auth.authenticate(SUPPORT)  # matches the first client
    assert len(calls) == len(CONFIGURED)


def test_only_digests_are_kept() -> None:
    auth = ClientAuthenticator(CONFIGURED, ENV)
    assert SUPPORT not in repr(vars(auth))
    assert ADMIN not in repr(vars(auth))


@pytest.mark.parametrize(
    "env",
    [{"ADMIN_SECRET": ADMIN}, {**ENV, "SUPPORT_SECRET": ""}, {**ENV, "SUPPORT_SECRET": "x" * 31}],
)
def test_missing_or_short_secret_is_a_startup_error(env: dict[str, str]) -> None:
    with pytest.raises(AuthSetupError) as exc:
        ClientAuthenticator(CONFIGURED, env)
    message = str(exc.value)
    assert "support-bot" in message and "SUPPORT_SECRET" in message
    assert "x" * 31 not in message


def test_two_clients_with_the_same_secret_are_refused() -> None:
    with pytest.raises(AuthSetupError, match="support-bot.*ops|ops.*support-bot"):
        ClientAuthenticator(CONFIGURED, {"SUPPORT_SECRET": SUPPORT, "ADMIN_SECRET": SUPPORT})


def test_a_secret_shaped_like_a_token_is_refused() -> None:
    """It would be sent to token verification and never match its client."""
    with pytest.raises(AuthSetupError, match="support-bot.*looks like a token"):
        ClientAuthenticator(CONFIGURED, {**ENV, "SUPPORT_SECRET": "a" * 20 + "." + "b" * 20 + ".c"})
