"""Client credentials: applications calling the API with their own secret (spec 017, R6).

Secrets are read once at startup from the variable each client's ``secret_ref`` names
(environment first, then ``./.env``) and only their SHA-256 digests are kept. A presented
value is compared with every client's digest in constant time, with no early exit, so
the time taken says nothing about which client, or how much of a secret, matched.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections.abc import Mapping

from openrag.auth.errors import AuthError, AuthSetupError
from openrag.core.config import ClientCredential
from openrag.core.models import Principal

log = logging.getLogger("openrag.auth")

MIN_SECRET_LENGTH = 32
# Bearer values of this shape go to token verification, never to client matching.
JWT_SHAPE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$")


class ClientAuthenticator:
    def __init__(self, clients: list[ClientCredential], env: Mapping[str, str | None]) -> None:
        self._clients: list[tuple[bytes, ClientCredential]] = []
        owners: dict[bytes, str] = {}
        for client in clients:
            secret = env.get(client.secret_ref) or ""
            if len(secret) < MIN_SECRET_LENGTH:
                problem = "is not set" if not secret else "is shorter than 32 characters"
                raise AuthSetupError(
                    f"auth.clients '{client.name}': the variable {client.secret_ref} "
                    f"(secret_ref) {problem}"
                )
            if JWT_SHAPE.match(secret):
                raise AuthSetupError(
                    f"auth.clients '{client.name}': the secret in {client.secret_ref} looks "
                    "like a token (three dot-separated parts); use a random secret without dots"
                )
            digest = hashlib.sha256(secret.encode()).digest()
            if digest in owners:
                raise AuthSetupError(
                    f"auth.clients '{owners[digest]}' and '{client.name}' use the same secret"
                )
            owners[digest] = client.name
            self._clients.append((digest, client))

    def authenticate(self, value: str) -> Principal:
        presented = hashlib.sha256(value.encode()).digest()
        match: ClientCredential | None = None
        for digest, client in self._clients:  # always all of them: no early exit
            if hmac.compare_digest(presented, digest):
                match = client
        if match is None:
            log.warning("Client credential refused: Unknown client credential")
            raise AuthError("Unknown client credential")
        return Principal(
            user_id=f"client:{match.name}",
            groups=set(match.groups),
            admin=match.admin,
            method="client",
        )
