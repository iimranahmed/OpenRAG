"""The API in secured and dev mode (spec 017, contracts/auth-api.md)."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import pytest
from auth_helpers import AUDIENCE, ISSUER, FakeProvider, rsa_key, sign
from config_helpers import dev_config
from conftest import PUBLIC_TEXT, RESTRICTED_TEXT, FakeLLM
from fastapi.testclient import TestClient

from openrag.api.app import create_app
from openrag.auth import build_authenticator
from openrag.core.config import AccessConfig, AuthConfig, OpenRAGConfig, SourceConfig
from openrag.core.models import SourceType

CLIENT_SECRET = "s3cret-value-for-the-support-bot-0123456789"
ADMIN_SECRET = "an0ther-secret-for-the-admin-client-9876543210"
OIDC = {"issuer": ISSUER, "audience": AUDIENCE}


def sources(two_sources: tuple[Path, Path], restricted_access: dict[str, Any]) -> list[Any]:
    restricted, public = two_sources
    return [
        SourceConfig(
            type=SourceType.FILES,
            name="ledger",
            options={"path": str(restricted)},
            access=AccessConfig(**restricted_access),
        ),
        SourceConfig(
            type=SourceType.FILES,
            name="lunch",
            options={"path": str(public)},
            access=AccessConfig(public=True),
        ),
    ]


def secured_app(
    provider: FakeProvider | None,
    srcs: list[Any] | None = None,
    llm: FakeLLM | None = None,
    monkeypatch: pytest.MonkeyPatch | None = None,
    **auth: Any,
) -> TestClient:
    fields: dict[str, Any] = {"mode": "secured", **auth}
    if provider is not None:
        fields.setdefault("oidc", OIDC)
    if monkeypatch is not None:
        monkeypatch.setenv("OPENRAG_CLIENT_SUPPORT", CLIENT_SECRET)
        monkeypatch.setenv("OPENRAG_CLIENT_ADMIN", ADMIN_SECRET)
    cfg = OpenRAGConfig(auth=AuthConfig.model_validate(fields), sources=srcs or [])
    http = (provider or FakeProvider()).client()
    return TestClient(
        create_app(cfg, llm=llm or FakeLLM(), authenticator=build_authenticator(cfg, http=http))  # type: ignore[arg-type]
    )


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def sync_as_admin(c: TestClient, provider: FakeProvider, *names: str) -> None:
    for name in names:
        r = c.post(f"/v1/sources/{name}/sync", headers=bearer(admin_token(provider)))
        assert r.status_code == 200, r.text


def admin_token(provider: FakeProvider) -> str:
    return provider.token(sub="admin", email="admin@acme.test", groups=["openrag-admins"])


SEARCH = ("POST", "/v1/search", {"query": "ledger reconciliation"})
QUERY = ("POST", "/v1/query", {"question": "What is reconciled?"})
DOCUMENT = ("GET", "/v1/documents/anything", None)
PROTECTED = [SEARCH, QUERY, DOCUMENT]


def call(c: TestClient, endpoint: tuple[str, str, Any], headers: dict[str, str]) -> Any:
    method, path, body = endpoint
    return c.request(method, path, json=body, headers=headers)


# T014


@pytest.mark.parametrize("endpoint", PROTECTED, ids=lambda e: e[1])
@pytest.mark.parametrize(
    ("make", "detail"),
    [
        (lambda p: None, "Missing credentials"),
        (lambda p: "not.a.jwt", "Malformed token"),
        (lambda p: sign(rsa_key(p.key.kid)), "Invalid token signature"),
        (lambda p: p.token(exp=int(time.time()) - 600), "Token expired"),
        (lambda p: p.token(nbf=int(time.time()) + 600), "Token not yet valid"),
        (lambda p: p.token(iss="https://evil.example.test"), "Wrong token issuer"),
        (lambda p: p.token(aud="other"), "Wrong token audience"),
        (lambda p: sign(rsa_key("stranger")), "Unknown signing key"),
    ],
)
def test_refusals_are_401_with_a_challenge(endpoint: Any, make: Any, detail: str) -> None:
    provider = FakeProvider()
    with secured_app(provider) as c:
        token = make(provider)
        r = call(c, endpoint, bearer(token) if token else {})
        assert r.status_code == 401, r.text
        assert r.json() == {"detail": detail}
        challenge = r.headers["WWW-Authenticate"]
        assert challenge.startswith('Bearer realm="openrag"')
        if detail == "Missing credentials":
            assert "error=" not in challenge
        else:
            assert f'error="invalid_token", error_description="{detail}"' in challenge


@pytest.mark.parametrize("endpoint", PROTECTED, ids=lambda e: e[1])
def test_provider_down_is_503_with_retry_after(endpoint: Any) -> None:
    provider = FakeProvider(down=True)
    with secured_app(provider) as c:
        r = call(c, endpoint, bearer(FakeProvider().token()))
        assert r.status_code == 503
        assert r.headers["Retry-After"] == "30"
        assert "Identity provider unavailable" in r.json()["detail"]


def test_valid_token_is_served(two_sources: tuple[Path, Path]) -> None:
    provider = FakeProvider()
    llm = FakeLLM()
    srcs = sources(two_sources, {"public": True})
    with secured_app(provider, srcs, llm, admin_group="openrag-admins") as c:
        sync_as_admin(c, provider, "ledger", "lunch")
        me = bearer(provider.token())
        assert c.post("/v1/search", json={"query": "lunch menu"}, headers=me).json()
        assert c.post("/v1/query", json={"question": "lunch?"}, headers=me).status_code == 200
        hit = c.post("/v1/search", json={"query": "lunch menu"}, headers=me).json()[0]
        doc = c.get(f"/v1/documents/{hit['chunk']['document_id']}", headers=me)
        assert doc.status_code == 200


def test_dev_headers_alone_are_refused_and_never_change_a_token_identity(
    two_sources: tuple[Path, Path],
) -> None:
    provider = FakeProvider()
    srcs = sources(two_sources, {"groups": ["payments"]})
    with secured_app(provider, srcs, admin_group="openrag-admins") as c:
        sync_as_admin(c, provider, "ledger", "lunch")
        dev = {"X-OpenRAG-User": "alice@acme.test", "X-OpenRAG-Groups": "payments"}
        for endpoint in PROTECTED:
            assert call(c, endpoint, dev).status_code == 401
        outsider = bearer(provider.token(email="bob@acme.test", groups=[]))
        hits = c.post(
            "/v1/search", json={"query": "ledger reconciliation"}, headers={**dev, **outsider}
        ).json()
        assert not any(RESTRICTED_TEXT in h["chunk"]["content"] for h in hits)


def test_health_is_open() -> None:
    with secured_app(FakeProvider()) as c:
        r = c.get("/v1/health")
        assert r.status_code == 200 and r.json()["auth"] == "secured"


def test_authentication_comes_before_not_found() -> None:
    """FR-012: an unauthenticated request learns nothing, not even whether a thing exists."""
    with secured_app(FakeProvider()) as c:
        assert c.get("/v1/documents/does-not-exist").status_code == 401
        assert c.post("/v1/sources/does-not-exist/sync").status_code == 401
        assert c.get("/v1/sources").status_code == 401


def test_non_bearer_authorization_is_missing_credentials() -> None:
    with secured_app(FakeProvider()) as c:
        r = c.post(
            "/v1/search", json={"query": "x"}, headers={"Authorization": "Basic Zm9vOmJhcg=="}
        )
        assert r.status_code == 401 and r.json()["detail"] == "Missing credentials"


# T015: permissions (Principle I)


def test_token_identity_decides_what_is_seen(two_sources: tuple[Path, Path]) -> None:
    provider = FakeProvider()
    llm = FakeLLM()
    srcs = sources(two_sources, {"groups": ["payments"]})
    with secured_app(provider, srcs, llm, admin_group="openrag-admins") as c:
        sync_as_admin(c, provider, "ledger", "lunch")
        q = {"query": "ledger reconciliation payments vault"}
        member = bearer(provider.token(email="carol@acme.test", groups=["payments"]))
        outsider = bearer(provider.token(email="bob@acme.test", groups=["eng"]))
        assert any(
            RESTRICTED_TEXT in h["chunk"]["content"]
            for h in c.post("/v1/search", json=q, headers=member).json()
        )
        hits = c.post("/v1/search", json=q, headers=outsider).json()
        assert not any(RESTRICTED_TEXT in h["chunk"]["content"] for h in hits)
        llm.calls.clear()
        c.post("/v1/query", json={"question": "What is reconciled in the vault?"}, headers=outsider)
        assert not any(RESTRICTED_TEXT in prompt for _, prompt in llm.calls)
        assert any(
            PUBLIC_TEXT in h["chunk"]["content"]
            for h in c.post("/v1/search", json={"query": "lunch menu"}, headers=outsider).json()
        )


def test_user_restricted_content_needs_the_verified_user(two_sources: tuple[Path, Path]) -> None:
    provider = FakeProvider()
    srcs = sources(two_sources, {"users": ["alice@acme.test"]})
    with secured_app(provider, srcs, admin_group="openrag-admins") as c:
        sync_as_admin(c, provider, "ledger", "lunch")
        q = {"query": "ledger reconciliation"}
        alice = bearer(provider.token())
        other = bearer(provider.token(email="bob@acme.test"))
        assert any(
            RESTRICTED_TEXT in h["chunk"]["content"]
            for h in c.post("/v1/search", json=q, headers=alice).json()
        )
        assert not any(
            RESTRICTED_TEXT in h["chunk"]["content"]
            for h in c.post("/v1/search", json=q, headers=other).json()
        )


# T034 (US5): dev mode


def test_dev_mode_is_announced_and_behaves_as_before(
    two_sources: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="openrag.auth")
    with TestClient(
        create_app(dev_config(sources=sources(two_sources, {"groups": ["payments"]})))
    ) as c:
        assert any("NOT verified" in r.getMessage() for r in caplog.records)
        assert c.get("/v1/health").json()["auth"] == "dev"
        assert c.post("/v1/sources/ledger/sync").status_code == 200  # everyone is admin
        assert c.get("/v1/sources").status_code == 200
        q = {"query": "ledger reconciliation"}
        member = {"X-OpenRAG-User": "carol", "X-OpenRAG-Groups": "payments"}
        assert any(
            RESTRICTED_TEXT in h["chunk"]["content"]
            for h in c.post("/v1/search", json=q, headers=member).json()
        )
        assert c.post("/v1/search", json=q, headers={"X-OpenRAG-User": "bob"}).json() == []


# T022 (US2): the proven identity matches source permissions


@pytest.mark.parametrize(
    ("claims", "sees_user_doc", "sees_group_doc"),
    [
        ({"email": "Alice@Acme.test"}, True, False),  # scenario 1: case-insensitive
        ({"email": "bob@acme.test", "groups": ["Payments Team"]}, False, True),  # 2: mapped
        (
            {"email": "alice@acme.test", "email_verified": False, "groups": ["payments"]},
            False,
            True,
        ),
        ({"email": None, "groups": None}, False, False),  # 4: public only
    ],
)
def test_identity_matches_source_permissions(
    tmp_path: Path, claims: dict[str, Any], sees_user_doc: bool, sees_group_doc: bool
) -> None:
    folders = {}
    for name, text in (
        ("alice", "Alice personal roadmap notes."),
        ("payments", "Payments vault reconciliation."),
        ("public", "Cafeteria lunch menu."),
    ):
        folders[name] = tmp_path / name
        folders[name].mkdir()
        (folders[name] / f"{name}.md").write_text(f"# {name}\n\n{text}\n")
    access = {
        "alice": {"users": ["alice@acme.test"]},
        "payments": {"groups": ["payments"]},
        "public": {"public": True},
    }
    srcs = [
        SourceConfig(
            type=SourceType.FILES,
            name=n,
            options={"path": str(folders[n])},
            access=AccessConfig(**access[n]),
        )
        for n in folders
    ]
    provider = FakeProvider()
    with secured_app(
        provider,
        srcs,
        admin_group="openrag-admins",
        group_map={"Payments Team": "payments"},
    ) as c:
        sync_as_admin(c, provider, *folders)
        token = bearer(provider.token(**claims))
        seen = {
            h["chunk"]["document_id"].split(":")[-1]
            for q in ("roadmap notes", "vault reconciliation", "lunch menu")
            for h in c.post("/v1/search", json={"query": q}, headers=token).json()
        }
        assert ("alice.md" in seen) is sees_user_doc
        assert ("payments.md" in seen) is sees_group_doc
        assert "public.md" in seen


# T027 (US3): clients


CLIENTS = [
    {"name": "support-bot", "secret_ref": "OPENRAG_CLIENT_SUPPORT", "groups": ["support"]},
    {"name": "ops", "secret_ref": "OPENRAG_CLIENT_ADMIN", "admin": True},
]


def _support_sources(tmp_path: Path) -> list[Any]:
    srcs = []
    for name, text, access in (
        ("kb", "Refund escalation playbook.", {"groups": ["support"]}),
        ("hr", "Salary review playbook.", {"groups": ["hr"]}),
    ):
        folder = tmp_path / name
        folder.mkdir()
        (folder / f"{name}.md").write_text(f"# {name}\n\n{text}\n")
        srcs.append(
            SourceConfig(
                type=SourceType.FILES,
                name=name,
                options={"path": str(folder)},
                access=AccessConfig(**access),
            )
        )
    return srcs


def test_client_sees_what_its_groups_see(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with secured_app(
        None, _support_sources(tmp_path), monkeypatch=monkeypatch, clients=CLIENTS
    ) as c:
        for name in ("kb", "hr"):
            assert (
                c.post(f"/v1/sources/{name}/sync", headers=bearer(ADMIN_SECRET)).status_code == 200
            )
        hits = c.post(
            "/v1/search", json={"query": "playbook"}, headers=bearer(CLIENT_SECRET)
        ).json()
        assert {h["chunk"]["document_id"] for h in hits} == {"kb:kb.md"}
        assert c.get("/v1/health").json()["auth"] == "secured"


def test_removed_client_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with secured_app(None, monkeypatch=monkeypatch, clients=CLIENTS[1:]) as c:
        r = c.post("/v1/search", json={"query": "x"}, headers=bearer(CLIENT_SECRET))
        assert r.status_code == 401 and r.json()["detail"] == "Unknown client credential"


def test_tokens_and_client_secrets_side_by_side(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider()
    with secured_app(provider, monkeypatch=monkeypatch, clients=CLIENTS) as c:
        for credential in (provider.token(), CLIENT_SECRET):
            r = c.post("/v1/search", json={"query": "x"}, headers=bearer(credential))
            assert r.status_code == 200, r.text
        assert provider.jwks_requests == 1  # the client secret never went to the provider


# T028 (US3, SC-006): no secret anywhere


def test_no_token_or_secret_in_logs_or_responses(
    two_sources: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import hashlib

    caplog.set_level(logging.DEBUG)
    provider = FakeProvider()
    good = provider.token()
    forged = sign(rsa_key(provider.key.kid))
    expired = provider.token(exp=int(time.time()) - 600)
    overage = provider.token(hasgroups=True)
    wrong_secret = "not-the-secret-but-long-enough-0123456789"
    secrets = [good, forged, expired, overage, CLIENT_SECRET, ADMIN_SECRET, wrong_secret]
    bodies: list[str] = []
    srcs = sources(two_sources, {"groups": ["payments"]})
    with secured_app(
        provider, srcs, monkeypatch=monkeypatch, clients=CLIENTS, admin_group="openrag-admins"
    ) as c:
        for credential in secrets:
            for endpoint in [*PROTECTED, ("GET", "/v1/sources", None)]:
                r = call(c, endpoint, bearer(credential))
                bodies.append(r.text + repr(dict(r.headers)))
        provider.down = True
        r = call(c, SEARCH, bearer(sign(rsa_key("new-key"))))
        bodies.append(r.text + repr(dict(r.headers)))
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    everything = logged + "\n".join(bodies)
    for secret in secrets:
        for form in (secret, hashlib.sha256(secret.encode()).hexdigest()):
            assert form not in everything
        if secret.count(".") == 2:  # a token's signature part alone is also a secret
            assert secret.split(".")[2] not in everything


# T031 (US4): only administrators manage sources


ADMIN_ENDPOINTS = [("POST", "/v1/sources/lunch/sync", None), ("GET", "/v1/sources", None)]


@pytest.mark.parametrize("endpoint", ADMIN_ENDPOINTS, ids=lambda e: e[1])
def test_admin_endpoints(
    endpoint: Any, two_sources: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider()
    srcs = sources(two_sources, {"public": True})
    with secured_app(
        provider,
        srcs,
        monkeypatch=monkeypatch,
        clients=CLIENTS,
        admin_group="openrag-admins",
        group_map={"IT Admins": "openrag-admins"},
    ) as c:
        allowed = [
            admin_token(provider),
            provider.token(groups=["IT Admins"]),  # admin group after mapping
            ADMIN_SECRET,  # client with admin: true
        ]
        for credential in allowed:
            assert call(c, endpoint, bearer(credential)).status_code == 200
        for credential in (provider.token(groups=["eng"]), CLIENT_SECRET):
            r = call(c, endpoint, bearer(credential))
            assert r.status_code == 403 and r.json() == {"detail": "Administrator access required"}
        assert call(c, endpoint, {}).status_code == 401
        dev = {"X-OpenRAG-User": "root", "X-OpenRAG-Groups": "openrag-admins"}
        assert call(c, endpoint, dev).status_code == 401  # SC-002: never admin


@pytest.mark.parametrize("endpoint", ADMIN_ENDPOINTS, ids=lambda e: e[1])
def test_nobody_is_admin_when_none_is_configured(
    endpoint: Any, two_sources: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider()
    srcs = sources(two_sources, {"public": True})
    with secured_app(provider, srcs, monkeypatch=monkeypatch, clients=CLIENTS[:1]) as c:
        for credential in (provider.token(groups=["openrag-admins"]), CLIENT_SECRET):
            assert call(c, endpoint, bearer(credential)).status_code == 403
