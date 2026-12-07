# story-access

## Purpose

Who can read, list, create, edit, and delete a story. A story has exactly one author, a visibility scope, a draft/published status, and zero or more associated legacies. Scopes define the audience; membership roles define capabilities.

Note: scenarios below encode the owner-recorded decisions on `proposal.md` Open Questions Q2, Q3, Q5, Q6 (2026-07-08).

## Requirements

### Requirement: Story visibility scopes
A story SHALL have exactly one visibility scope: `public`, `private`, or `personal`. New stories SHALL default to `private`. The API SHALL reject any other value, and the database SHALL refuse to store one.

#### Scenario: Invalid scope rejected
- **WHEN** a client creates or updates a story with `visibility: "friends"`
- **THEN** the API responds 422 and the story is unchanged

#### Scenario: Default scope
- **WHEN** a member creates a story without specifying visibility
- **THEN** the stored story has visibility `private`

### Requirement: Public story access
A `public` story SHALL be readable by any authenticated user, and SHALL appear in the unauthenticated public story list for its legacy.

#### Scenario: Unauthenticated public list
- **WHEN** an unauthenticated client requests the public stories of a legacy
- **THEN** only stories with visibility `public` and status `published` are returned

#### Scenario: Authenticated non-member reads public story
- **WHEN** an authenticated user with no membership in any associated legacy requests a `public` story's detail
- **THEN** the story is returned

### Requirement: Personal story access
A `personal` story SHALL be readable only by its author, on every surface (detail, lists, AI retrieval, graph context). A `personal` story SHALL never be granted to another user by membership, role, or legacy link.

#### Scenario: Non-author denied
- **WHEN** any user other than the author requests a `personal` story's detail
- **THEN** the API responds 403

#### Scenario: Author sees own personal stories in lists
- **WHEN** the author lists stories for a legacy the story is associated with
- **THEN** the `personal` story is included for the author and excluded for every other member

### Requirement: Private story access
A `private` story SHALL be readable by its author and by every non-pending member of any associated legacy, regardless of role (per Q5: scopes are audience, roles are capabilities). A `private` story with no legacy associations SHALL be readable only by its author.

#### Scenario: Member of any associated legacy reads
- **WHEN** a story is associated with legacies A and B, and a non-pending member of B (role `admirer`) requests its detail
- **THEN** the story is returned

#### Scenario: Non-member denied
- **WHEN** a user who is not a member of any associated legacy (and has no legacy-link grant) requests a `private` story's detail
- **THEN** the API responds 403

#### Scenario: Orphaned private story
- **WHEN** a `private` story has no legacy associations and a user other than the author requests it
- **THEN** the API responds 403

### Requirement: Draft stories are invisible to non-authors
A story with status `draft` SHALL be returned only to its author. Other users SHALL receive 404 (not 403) so the draft's existence is not disclosed, even when its visibility scope would otherwise allow access. Drafts SHALL be excluded from all lists, retrieval, and graph surfaces for non-authors.

#### Scenario: Member requests another member's draft
- **WHEN** a non-pending member of the story's legacy requests a `draft` story authored by someone else
- **THEN** the API responds 404

### Requirement: Story creation requires a contributing role
Creating a story SHALL require the user to hold role `advocate` or higher in at least one target legacy (per Q6; `admirer` is view-only). Associating an existing story with additional legacies SHALL apply the same rule per added legacy.

#### Scenario: Admirer cannot create
- **WHEN** a user whose only membership in the target legacy is `admirer` creates a story there
- **THEN** the API responds 403

#### Scenario: Advocate creates
- **WHEN** an `advocate` member of the target legacy creates a story there
- **THEN** the story is created with that user as author

### Requirement: Author-only editing
Only the story's author SHALL modify any story-owned state. This covers the story's content, title, visibility, status and teller, and equally its **versions and drafts**, **AI-assisted rewrite output**, and **evolution-session state**. No membership role SHALL grant edit access to another user's story, on any surface, including AI-assisted ones. The one exception SHALL be that a member named as a story's teller may clear their own name from a story they can read, as `story-tellers` describes; that grants no other change.

#### Scenario: Legacy creator cannot edit another's story
- **WHEN** the `creator` of an associated legacy attempts to update a story authored by someone else
- **THEN** the API responds 403 and the story is unchanged

#### Scenario: Reader of a public story cannot rewrite it
- **WHEN** an authenticated user who is not the author requests an AI rewrite of a `public` story
- **THEN** the API responds 403, no new version is created, and the author's existing draft and evolution session are unchanged

#### Scenario: Legacy member cannot manage another author's versions
- **WHEN** a non-pending member of an associated legacy attempts to create, restore, or delete a version of a story authored by someone else
- **THEN** the API responds 403 and no version is created, restored, or deleted

#### Scenario: Named teller clears their name
- **WHEN** a member named as teller of a story they can read, and not its author, clears their name
- **THEN** the story has no teller and every other field of the story is unchanged

#### Scenario: Named teller cannot name someone else
- **WHEN** a member named as teller, and not the author, tries to set the story's teller to another person
- **THEN** the API responds 403 and the teller is unchanged

### Requirement: Write access is never inferred from read access
An endpoint that mutates story-owned state SHALL authorize the mutation against the write rule above. Read access SHALL NOT be sufficient to authorize any mutation, regardless of the story's visibility scope. An endpoint whose writes are keyed entirely to the calling user's own records (for example, that user's extracted story context) is not a story mutation and remains governed by the read rule.

#### Scenario: Read grant does not confer write
- **WHEN** a user has read access to a story through visibility, legacy membership, or a legacy-link share, and is not its author
- **THEN** every endpoint that would modify that story's content, versions, drafts, or evolution state responds 403 and the story's state is unchanged

#### Scenario: Per-user derived data still follows the read rule
- **WHEN** a user with read access to a story triggers extraction of their own story context, or pins or dismisses one of their own extracted facts
- **THEN** the request succeeds and affects only that user's records, leaving the story and every other user's records unchanged

### Requirement: Write endpoints do not disclose another author's draft
A write request against a story with status `draft` authored by someone else SHALL respond 404, not 403, so the draft's existence is not disclosed — matching the read rule. This SHALL hold on every write surface, including update, versions, evolution, and AI rewrite.

#### Scenario: Non-author writes to another author's draft
- **WHEN** a user who is not the author attempts to update, version, evolve, or rewrite a story whose status is `draft`
- **THEN** the API responds 404 and nothing is created or modified

### Requirement: Story deletion rights
A story SHALL be deletable by its author, and by a `creator` of any associated legacy.

#### Scenario: Legacy creator deletes
- **WHEN** the `creator` of an associated legacy deletes a story authored by someone else
- **THEN** the story is deleted

#### Scenario: Admin cannot delete another's story
- **WHEN** an `admin` of an associated legacy attempts to delete a story authored by someone else
- **THEN** the API responds 403

### Requirement: Legacy-link share grants
When two legacies have an **active** legacy link, members of one legacy SHALL gain read access to the other legacy's stories according to the sharing side's share mode: `all` grants every `public` and `private` story; `selective` grants only stories with an explicit share record. Link-shared stories SHALL be subject to the same audience rule as local `private` stories (per Q3) and SHALL appear in the receiving legacy's story lists attributed to their origin legacy (per Q2). Grants SHALL apply identically on every surface, including the story detail endpoint. `personal` stories and drafts SHALL never cross a link.

#### Scenario: Share-mode all grants detail access
- **WHEN** legacies A and B have an active link, B's share mode is `all`, and a member of A requests the detail of a `private` published story in B
- **THEN** the story is returned

#### Scenario: Selective mode limits the grant
- **WHEN** B's share mode is `selective` and only story S1 has a share record, and a member of A requests story S2 from B
- **THEN** the API responds 403

#### Scenario: Inactive links grant nothing
- **WHEN** a link between A and B is `pending`, `rejected`, or `revoked`, and a member of A requests a `private` story in B
- **THEN** the API responds 403

#### Scenario: Revocation is immediate
- **WHEN** an active link is revoked and a member of A then requests a previously link-shared story in B
- **THEN** the API responds 403

### Requirement: Access decisions are identical on every surface
For a given user and story, the read decision SHALL be the same on the story detail endpoint, story lists, AI/RAG retrieval, and graph-context filtering. No surface SHALL grant access that another denies.

#### Scenario: AI-visible story is directly readable
- **WHEN** a story is eligible to appear in a user's AI conversation context
- **THEN** a request by that user for the story's detail endpoint succeeds

#### Scenario: Denied story never reaches AI context
- **WHEN** a user may not read a story per the rules above
- **THEN** that story's content is excluded from the user's AI retrieval and graph-context results
