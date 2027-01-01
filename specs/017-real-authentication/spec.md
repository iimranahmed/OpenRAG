# Feature Specification: Real authentication

**Feature Branch**: `017-real-authentication`

**Created**: 2027-01-01

**Status**: Draft

**Input**: User description: "Issue #4 — Real authentication (replace dev identity headers). The API trusts `X-OpenRAG-User` / `X-OpenRAG-Groups` headers. Replace with OIDC/SSO and map identities to source-system accounts so ACL filtering is trustworthy."

## Background

Every permission guarantee in OpenRAG ends at one question: *who is asking?* Today the
answer is whatever the caller writes in two request headers. Anyone who can reach the API
can claim to be any user, or a member of any group, and read everything that user or group
may read. The sync and source-listing endpoints have no check at all, so anyone can also
start a sync of any source. The constitution already says the dev-mode headers MUST NOT be
used in production; this feature provides what production uses instead.

Source permissions are stored as user and group names taken from each source: email
addresses for Jira (spec 016), and the names an administrator writes in `openrag.yaml`
for files and git sources (ADR 0008). The identity a caller proves therefore has to come
out as the same kind of names, or permission checks silently match nothing (or the wrong
people).

## Clarifications

### Session 2027-01-01

- Q: Which ways of proving identity? → A: Tokens issued by an OIDC identity provider,
  verified by the API, plus administrator-issued client credentials for services.
  Interactive browser login is left to the Web UI (#12).
- Q: Where does group membership come from? → A: A group claim inside the token,
  configured in the identity provider, with the administrator's optional name mapping.
  Directory lookups are out of scope.
- Q: Who may start syncs and list sources? → A: Members of an administrator group named
  in the configuration, and client credentials marked as administrator.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only a proven identity can search and ask (Priority: P1)

An administrator connects OpenRAG to the organization's identity provider. From then on a
person or application calling search, question answering or document retrieval must
present proof of identity issued by that provider. OpenRAG accepts the identity only if
the proof is genuine, unexpired and meant for OpenRAG, and then answers with exactly the
content that identity may see. Requests without proof, or with the dev-mode headers, are
refused.

**Why this priority**: Without it, every permission mirrored from a source can be
bypassed by editing a header. It is the precondition for any shared deployment.

**Independent Test**: Configure a test identity provider, index content restricted to
different users and groups, and call the search endpoint with valid, expired, forged,
wrong-audience and missing proofs, and with dev headers. Only valid proofs return results,
and each returns only what that identity may see.

**Acceptance Scenarios**:

1. **Given** authentication is configured and content is restricted to group `payments`,
   **When** a caller presents a valid proof for a user in `payments`, **Then** search
   returns that content.
2. **Given** the same setup, **When** a caller presents a valid proof for a user not in
   `payments`, **Then** the content is not returned, exactly as today's permission
   filtering behaves.
3. **Given** authentication is configured, **When** a request has no proof, an expired
   proof, a proof with an invalid signature, a proof issued by another provider, or a
   proof meant for another application, **Then** it is refused with an "unauthenticated"
   response that says which of these applies without revealing anything indexed.
4. **Given** authentication is configured, **When** a request carries the dev-mode
   identity headers (with or without a valid proof), **Then** the headers are ignored and
   never change the identity.
5. **Given** authentication is configured, **When** the health endpoint is called without
   proof, **Then** it still answers, so load balancers and container health checks keep
   working.

---

### User Story 2 - The proven identity matches source permissions (Priority: P1)

The identity OpenRAG derives from the proof is expressed in the same terms the sources
use: the user's email address (lower-cased) as the user name, and the group names the
identity provider reports. An administrator can map identity-provider group names to the
group names used in source permissions where they differ, so a person in the IdP group
`Payments Team` matches content restricted to `payments`.

**Why this priority**: Authentication that yields identities the permission data never
mentions either hides everything (users see nothing) or, worse, tempts operators into
making content public. It must ship together with US1.

**Independent Test**: Index Jira-style content restricted to an email and files content
restricted to a configured group; sign in as users whose IdP groups need mapping, don't
need mapping, or are unmapped; check each sees exactly the expected documents.

**Acceptance Scenarios**:

1. **Given** content restricted to user `alice@acme.test`, **When** Alice signs in and the
   provider reports her email as `Alice@Acme.test`, **Then** she sees the content (emails
   compare case-insensitively by lower-casing).
2. **Given** a group mapping from IdP group `Payments Team` to `payments`, **When** a
   member of `Payments Team` searches, **Then** content restricted to `payments` is
   returned.
3. **Given** a proof whose email the provider has not verified, **When** it is used,
   **Then** the email is not used as a user name (the caller keeps only group access), so
   nobody can claim another person's address.
4. **Given** a proof with no email and no groups, **When** it is used, **Then** the
   caller sees only public content.

---

### User Story 3 - Applications call OpenRAG with their own credentials (Priority: P2)

Scripts, back-end services and other non-interactive clients call OpenRAG with a
credential issued to that client, with a fixed identity (a name and the groups it may
read as) set by the administrator. Such a credential can be revoked without affecting
anyone else.

**Why this priority**: Most early integrations are services, not people; without this they
would have to borrow a person's identity.

**Independent Test**: Configure one client credential with group `support`; call search
with it, then with a wrong or revoked credential.

**Acceptance Scenarios**:

1. **Given** a client credential configured with groups `[support]`, **When** it calls
   search, **Then** it sees exactly what a member of `support` sees.
2. **Given** the credential is removed from the configuration, **When** it is used after
   the next restart, **Then** it is refused.
3. **Given** any configuration, **Then** credentials are never stored in the repository or
   shown in logs, errors or responses.

---

### User Story 4 - Only administrators manage sources (Priority: P2)

Starting a sync, and listing sources with their sync status, is limited to
administrators. Everyone else is refused, even with a valid identity.

**Why this priority**: A sync re-reads and re-embeds whole sources (slow, and costly with a
hosted model), and the source list reveals what is indexed. Today these endpoints are
open to anyone who can reach the API.

**Independent Test**: Call sync and source listing as an administrator, as an ordinary
authenticated user, and without proof.

**Acceptance Scenarios**:

1. **Given** authentication is configured, **When** an administrator starts a sync,
   **Then** it runs as today.
2. **Given** the same, **When** an ordinary authenticated user starts a sync or lists
   sources, **Then** it is refused as "forbidden".
3. **Given** the same, **When** an unauthenticated caller does so, **Then** it is refused
   as "unauthenticated".

---

### User Story 5 - Local development stays simple and can't leak into production (Priority: P3)

A developer running OpenRAG on a laptop can keep using the dev-mode headers, but only by
choosing dev mode explicitly. It is obvious at startup and in the health endpoint that
dev mode is on, and dev mode can't be mistaken for a secured setup.

**Why this priority**: Preserves today's quick local workflow (README "Try it", tests)
while making accidental production use loud.

**Independent Test**: Start with dev mode, with authentication configured, and with
neither; check which identities are accepted and what startup and health report.

**Acceptance Scenarios**:

1. **Given** dev mode is chosen, **When** the app starts, **Then** it logs a warning that
   identities are not verified, and the health endpoint reports the dev authentication
   mode.
2. **Given** dev mode is chosen, **When** a request carries the dev headers, **Then** they
   set the identity exactly as today.
3. **Given** a configuration that sets both dev mode and an identity provider, **When** the
   app starts, **Then** it refuses to start with an error naming the conflict.

### Edge Cases

- The identity provider is unreachable when OpenRAG needs its signing keys: requests that
  need them are refused as temporarily unavailable, never accepted unverified; startup
  does not depend on the provider being reachable.
- The provider rotates its signing keys: proofs signed with a new key are accepted without
  a restart.
- A proof whose clock is slightly ahead or behind: a small, documented clock tolerance
  applies; nothing beyond it.
- A group claim with hundreds of groups, or groups given as IDs rather than names: the
  documentation says how to configure the provider to send names (or only the groups
  OpenRAG needs), and the group mapping can map IDs to names. A token whose groups were
  left out for size gives no groups (FR-007) and is logged.
- A user whose email changes in the provider: they see what the new email may see, from
  the next request.
- Callers identified only by an opaque subject (no email, no groups): public content only
  (US2 scenario 4).
- The CLI (`openrag search`, `openrag sync`) runs on the server with direct database
  access; it is an operator tool and is not covered by API authentication.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: When an identity provider is configured, every endpoint except health MUST
  require a valid proof of identity; requests without one MUST be refused as
  unauthenticated.
- **FR-002**: A proof MUST be accepted only if its signature verifies against the
  configured provider's published keys, it was issued by that provider, it is meant for
  OpenRAG, and it is within its validity period (with a small documented clock
  tolerance). Anything else MUST be refused; verification MUST NOT be skipped when keys
  can't be fetched.
- **FR-003**: When an identity provider is configured, the dev-mode identity headers MUST
  be ignored.
- **FR-004**: The caller's user name MUST be their email address, lower-cased, and only if
  the provider marks it verified; otherwise the caller has no user name.
- **FR-005**: The caller's groups MUST come from the provider's group claim, after the
  administrator's optional group-name mapping. Unmapped groups pass through unchanged.
- **FR-006**: OpenRAG MUST accept two kinds of proof: tokens issued by the configured
  OIDC identity provider (sent with each request and verified by OpenRAG per FR-002), and
  administrator-issued client credentials (FR-009). Either or both may be configured.
  OpenRAG MUST NOT run an interactive browser login itself; that belongs to the Web UI
  (#12), which obtains tokens from the provider.
- **FR-007**: A token caller's groups MUST come only from the group claim inside the token
  (the claim name is configurable), after the mapping in FR-005. OpenRAG MUST NOT query the
  provider's directory. A token whose group claim is missing gives the caller no groups; a
  token that signals the groups were left out for size (e.g. an overage marker) MUST be
  treated the same way and logged, so access can only narrow.
- **FR-008**: Starting a sync and listing sources MUST be allowed only to callers in the
  administrator group named in the configuration (after group mapping) and to client
  credentials marked as administrator; every other authenticated caller MUST be refused
  as forbidden. With no administrator group and no administrator credential configured,
  nobody may use these endpoints over the API (the CLI still works).
- **FR-009**: Client credentials MUST be configured by reference to a secret (environment
  variable or secret manager), each with a name, groups and an administrator flag; they
  MUST be compared in constant time and never logged or returned.
- **FR-010**: Dev mode MUST be chosen explicitly (a configuration choosing no mode MUST
  refuse to start, naming the options); when it is on, the app MUST log a
  warning at startup and the health endpoint MUST report it. Configuring dev mode and an
  identity provider together MUST be refused at startup.
- **FR-011**: Refusals MUST distinguish "unauthenticated" (no or invalid proof) from
  "forbidden" (valid identity, not allowed), and MUST NOT reveal anything about indexed
  content.
- **FR-012**: Authentication and authorization MUST happen before any retrieval, model
  call or sync work starts.
- **FR-013**: The identity provider's signing keys MUST be cached and refreshed when a
  proof names an unknown key, with a limit on refresh frequency so forged proofs can't
  make OpenRAG flood the provider.
- **FR-014**: Search, question answering and document retrieval MUST apply permissions to
  the authenticated identity exactly as they do to the dev-header identity today; no
  retrieval or permission semantics change.

### Key Entities

- **Identity provider settings**: the provider's issuer address, the audience OpenRAG
  accepts, which claims carry email, email-verified and groups, the clock tolerance, and
  the group-name mapping.
- **Client credential**: a name, a secret reference, the groups it reads as, and whether
  it is an administrator.
- **Caller identity**: the user name (verified email or none), the set of groups, whether
  the caller is an administrator, and how it was authenticated (provider, client
  credential, dev). This is what permission checks use.
- **Authentication mode**: dev, or secured (identity provider and/or client credentials).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With authentication configured, 100% of requests to non-health endpoints
  with missing, expired, forged, wrong-issuer or wrong-audience proofs are refused, in an
  automated test suite that covers each case.
- **SC-002**: With authentication configured, 0 requests whose identity comes from the
  dev-mode headers succeed, in every endpoint test.
- **SC-003**: For a test corpus with content restricted by user, by group and by mapped
  group, every test identity sees exactly the documents the permission rules allow: 0
  extra, 0 missing.
- **SC-004**: An administrator can connect a standard OIDC provider by following the README
  in under 15 minutes, with no code changes.
- **SC-005**: Verifying an identity adds at most 5 ms to a request at the 95th percentile
  once the provider's keys are cached.
- **SC-006**: Credentials and tokens appear in 0 log lines, error messages or responses in
  the test suite.
- **SC-007**: Existing local setups keep working after an upgrade by adding one explicit
  dev-mode setting, documented in the upgrade notes.

## Assumptions

- The identity provider speaks OpenID Connect and publishes its signing keys (Okta,
  Microsoft Entra ID, Google Workspace, Keycloak, Auth0 and similar).
- Email addresses are how sources identify people: Jira stores emails (spec 016), and
  administrators are expected to write emails in files and git `access.users`. Mapping to
  other per-source user IDs is out of scope until a connector needs it.
- Group names in source permissions are written to match the provider's group names, or
  are bridged by the group mapping.
- OpenRAG runs behind TLS terminated by the deployment (load balancer, reverse proxy);
  serving TLS itself is out of scope.
- Revoking a person's access is done in the identity provider; OpenRAG honours it when the
  proof expires (no session store of its own in this feature).
- The CLI is an operator tool on the server and is out of scope.
- A configuration without any `auth` setting refuses to start and names the two options
  (dev mode, or an identity provider and/or client credentials), per spec 004's "fail
  loudly" rule. `openrag.yaml.example` chooses dev mode, so the README quick start keeps
  working; existing configs add one line (SC-007).
