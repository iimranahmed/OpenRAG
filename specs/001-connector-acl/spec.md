# Feature Specification: Configurable, Non-Public-by-Default Access for File and Git Sources

**Feature Branch**: `001-connector-acl`

**Created**: 2026-12-28

**Status**: Draft

**Input**: User description: "Issue #17 — Security: files and git connectors make every indexed document public. FilesConnector sets acl=ACL(public=True) on every document (src/openrag/connectors/files.py) and GitConnector inherits it, so indexing a private repository or folder makes its content searchable by every OpenRAG user, breaking constitution Principle I. Make the access rules configurable per source in openrag.yaml (users, groups, public), and default to not public: a files/git source with no access configured must not be visible to everyone (either visible to no one, or rejected at config validation until access is set explicitly). Tests must prove a non-public source's chunks are not returned to other users through vector, keyword and hybrid search. Short name: connector-acl."

**Tracking**: [#17](https://github.com/iimranahmed/OpenRAG/issues/17) · Constitution Principle I (Permission-Aware by Default)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Restrict a source to named users and groups (Priority: P1)

An operator indexes a private folder or repository (for example, the payments team's
service code) and states in the source's configuration who may see it: a list of users,
a list of groups, or both. Only those people find its content in search; everyone else
gets results as if the source did not exist.

**Why this priority**: This closes the live security gap. Today any indexed folder or
repository is visible to every user, so private content cannot safely be indexed at
all.

**Independent Test**: Configure one source restricted to group `payments` and index a
document with a distinctive phrase. Search for that phrase as a member of `payments`
(found) and as a user outside it (not found), using each search mode: meaning-based
(vector), keyword, and the combined (hybrid) search.

**Acceptance Scenarios**:

1. **Given** a source restricted to group `payments`, **When** a user in `payments`
   searches for text from that source, **Then** the matching content is returned.
2. **Given** the same source, **When** a user not in `payments` and not listed by name
   searches for the same text, **Then** no content from that source is returned, in
   vector, keyword and hybrid search alike.
3. **Given** a source restricted to user `alice`, **When** `alice` searches, **Then**
   she sees its content; **When** `bob` searches, **Then** he does not.
4. **Given** a source restricted to users `alice` and group `payments`, **When** a user
   matches either rule, **Then** the content is visible to them.
5. **Given** a restricted source and a public source both matching a query, **When** an
   unauthorized user searches, **Then** they see only the public source's content, and
   the number of results is not reduced because of hidden content they cannot see
   (they still get up to the requested number of visible results when enough exist).

---

### User Story 2 - Sources are not public unless the operator says so (Priority: P1)

An operator adds a folder or repository source without thinking about access. The
system must not silently make it visible to everyone. Making a source public is an
explicit, deliberate choice in its configuration.

**Why this priority**: A safe default is what makes the platform permission-aware "by
default" (Principle I). Without it, one forgotten setting re-opens the gap from
User Story 1.

**Independent Test**: Configure a files source and a git source with no access
settings and start the system: it refuses to start and names both sources. Add access
settings and it starts.

**Acceptance Scenarios**:

1. **Given** a files or git source with no access settings, **When** the system
   starts, **Then** it refuses to start with an error that names the source and says
   how to set its access; nothing from that source is indexed or visible to anyone.
2. **Given** that error, **When** the operator adds access settings to the source and
   starts again, **Then** the system starts normally.
3. **Given** a source explicitly marked public, **When** any user searches, **Then**
   its content is visible to all users, as today.
4. **Given** the example configuration shipped with the project, **When** a new user
   runs the quick start, **Then** it works out of the box, because the example states
   its access explicitly (the bundled documentation folder is marked public).

---

### User Story 3 - Changing a source's access takes effect on existing content (Priority: P2)

An operator tightens (or widens) who can see a source that is already indexed. After
the next sync of that source, every piece of its indexed content follows the new
rules, including files that have not changed since they were first indexed.

**Why this priority**: Access rules change over time (teams change, a repository goes
private). Without this, already-indexed content would keep its old, possibly public,
visibility until each file happened to be edited.

**Independent Test**: Index a source as public, change its access to group `payments`,
sync again without touching any file, and confirm an outside user no longer finds its
content (and the reverse for widening access).

**Acceptance Scenarios**:

1. **Given** a source indexed as public, **When** its access is changed to group
   `payments` and the source is synced, **Then** users outside `payments` no longer see
   any of its content, including unchanged files.
2. **Given** a source restricted to `payments`, **When** it is changed to public and
   synced, **Then** all users see its content.
3. **Given** the system was upgraded from a version where these sources were always
   public, **When** the operator follows the upgrade notes, **Then** they know that
   previously indexed content keeps its old visibility until the source is synced
   again, and how to do that.

### Edge Cases

- **Access settings name nobody**: a source whose access settings are present but grant
  no one (not public, no users, no groups) is treated like a source with no settings:
  the system refuses to start and names it (FR-004). (Removing a source from the
  configuration does not remove content already indexed from it; that is #6.)
- **Both public and named users/groups**: public wins (everyone can see it); the named
  lists are kept but have no extra effect. The configuration is accepted.
- **Malformed access settings** (wrong type, e.g. a single string where a list is
  expected, or unknown keys): rejected when the configuration is loaded, with a message
  naming the source and the problem; the system does not start with a misread rule.
- **User and group name matching**: names are matched exactly as written, and are
  case-sensitive; leading and trailing spaces are not significant.
- **Anonymous or unidentified callers** see only public content.
- **Sources with their own permission model** (future Jira, Confluence, databases) take
  access from the source system, not from these settings; this feature does not change
  them.
- **A source removed from the configuration**: its already-indexed content is not
  affected by this feature (removal of indexed content is tracked separately in #6).

## Clarifications

### Session 2026-12-28

- Q: What happens to a files or git source with no access settings? → A: The system
  refuses to start, with an error naming the source, until access is set explicitly
  (public, or named users and groups). Chosen over "index but visible to no one" so
  that mistakes fail loudly instead of silently returning nothing.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Each files and git source MUST accept access settings in its
  configuration: a public flag, a list of user names and a list of group names.
- **FR-002**: Every document indexed from such a source MUST carry exactly the access
  settings configured for that source.
- **FR-003**: A user MUST be shown content from a source only if the source is public,
  or the user is listed by name, or the user belongs to a listed group. This MUST hold
  for vector, keyword and hybrid search, and for any other way content is returned.
- **FR-004**: A files or git source with no access settings, or with settings that
  grant no one, MUST NOT be indexed: the system MUST refuse to start, with an error that names each such
  source and explains how to set its access (public, or named users and groups). No
  content from such a source is indexed or searchable.
- **FR-005**: Making a source public MUST require an explicit setting in that source's
  configuration.
- **FR-006**: Malformed access settings MUST be rejected when the configuration is
  loaded, with an error that names the source and the problem.
- **FR-007**: After a source's access settings change, the next sync of that source
  MUST apply the new settings to all of its indexed content, whether or not the
  underlying files changed.
- **FR-008**: Hidden content MUST NOT reduce the number of visible results a user
  receives when enough visible matches exist (within the existing search limits).
- **FR-009**: The example configuration and the documentation MUST show how to set
  access per source, state the default, and include upgrade notes for existing
  installations (re-sync to apply new rules).
- **FR-010**: Automated tests MUST demonstrate, against the real database used in
  production, that a restricted source's content is never returned to an unauthorized
  user through vector, keyword and hybrid search, and is returned to authorized users.

### Key Entities

- **Source**: a configured place content is indexed from (a folder or a repository),
  with a name and, now, access settings.
- **Access settings**: who may see a source's content: public (everyone), named users,
  named groups. Applied to every document from the source.
- **User identity**: the caller's user name and group memberships, as already provided
  to search today (development-mode headers until real authentication, #4).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the test suite, 0 pieces of restricted content are returned to
  unauthorized users across all three search modes, over every test query.
- **SC-002**: 100% of files and git sources without explicit access settings are
  refused at startup, with an error naming the source; none is ever indexed or visible.
- **SC-003**: An operator can restrict a source by adding at most three lines to its
  configuration, and the change applies to all of that source's content within one
  sync.
- **SC-004**: The quick start, using the shipped example configuration, still returns
  results for a new user with no extra steps.
- **SC-005**: Authorized users see the same results for a restricted source as they
  did when it was public (no loss of relevant results for people allowed to see it).

## Assumptions

- Access is set per source; different rules for sub-folders or individual files of
  one source are out of scope (a separate source per area can be used instead).
- User and group names are those supplied by the caller's identity today (development
  headers); mapping identities from a real identity provider is part of #4.
- Groups are defined only by name; there is no group management in OpenRAG.
- Configuration changes take effect when the system is restarted, as today; FR-007
  covers the content already indexed.
- Existing installations whose files or git sources have no access settings must add
  them before upgrading; this is a deliberate breaking change, covered by the upgrade
  notes (FR-009).
- The bundled documentation folder in the example configuration contains nothing
  sensitive, so marking it public in the example is appropriate.
- Removing indexed content for deleted files or removed sources is out of scope (#6).
