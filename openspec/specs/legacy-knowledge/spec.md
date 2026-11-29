# legacy-knowledge

## Purpose

Defines what the platform records as knowledge about a legacy: the people, places, events and objects named in its stories and the facts that connect them. It covers how that knowledge is gathered, the provenance and review status every item carries, who may see and review it, and what happens to it when stories, legacies or accounts are removed.

## Requirements

### Requirement: Knowledge is gathered from stories as suggestions
After a story is saved and indexed, the people, places, events and objects it names, and any relationship it states between a named person and the legacy's subject, SHALL be recorded as claims with status `proposed`. Gathering SHALL never delay or fail the story save.

#### Scenario: Story names a new person
- **WHEN** a member saves a story that describes "Aunt Rose" as the subject's aunt
- **THEN** the legacy has a person entity "Aunt Rose" and a `proposed` claim that she is family of the subject, each evidenced by that story

#### Scenario: Language model unavailable
- **WHEN** a story is saved while the language model is unavailable
- **THEN** the save succeeds and no claims are added for that story

#### Scenario: Low-confidence mention
- **WHEN** extraction reports an entity below the confidence threshold
- **THEN** no entity or claim is recorded for it

### Requirement: One entity per name with a stable identifier
Within a legacy, mentions of the same name and kind SHALL resolve to one entity. An entity's identifier SHALL NOT change when its stories are edited or indexed again.

#### Scenario: Second story names the same person
- **WHEN** a second story in the same legacy names "Aunt Rose"
- **THEN** the existing entity gains that story as evidence and no second entity is created

#### Scenario: Story indexed again
- **WHEN** a story is edited and indexed again without removing a name
- **THEN** the entity for that name keeps the same identifier

### Requirement: Every claim carries provenance
Every claim returned by the API SHALL state what asserted it (extraction with its model, or a member), when it was asserted, its confidence where one exists, its review status, and the evidence stories the caller may read.

#### Scenario: Reading an extracted claim
- **WHEN** a member reads a claim that extraction produced
- **THEN** the response identifies extraction and the model as its source, gives the confidence and the time, shows the status, and lists the readable evidence stories

### Requirement: Knowledge visibility follows story access
A claim SHALL be returned to a caller only when the caller can read at least one story that evidences it, as decided by `story-access`. An entity SHALL be returned only when at least one of its claims is. Evidence lists and counts SHALL include only stories the caller can read.

#### Scenario: Claim from a personal story
- **WHEN** a claim is evidenced only by another member's `personal` story
- **THEN** the claim and its entity are not returned to the caller, and no count reveals them

#### Scenario: Mixed evidence
- **WHEN** a claim is evidenced by one story the caller can read and one the caller cannot
- **THEN** the claim is returned with only the readable story listed as evidence

#### Scenario: Claim from another author's draft
- **WHEN** a claim is evidenced only by another author's draft story
- **THEN** the claim is not returned to the caller

### Requirement: Knowledge is limited to legacy members
Knowledge about a legacy SHALL be returned only to its members. Members below `advocate` SHALL receive `confirmed` claims only. Callers who are not members SHALL be refused without any knowledge being disclosed.

#### Scenario: Advocate reads knowledge
- **WHEN** an `advocate` requests a legacy's knowledge
- **THEN** they receive the `proposed` and `confirmed` claims their story access allows

#### Scenario: Admirer reads knowledge
- **WHEN** an `admirer` requests a legacy's knowledge
- **THEN** they receive only `confirmed` claims their story access allows

#### Scenario: Non-member requests knowledge
- **WHEN** a signed-in user who is not a member requests a legacy's knowledge
- **THEN** the request is refused and the response contains no entities or claims

### Requirement: Members review claims
A member with role `advocate` or above SHALL be able to mark a claim they can see as confirmed or disputed, change that mark, and withdraw it. A member SHALL hold at most one mark per claim.

#### Scenario: Confirming a claim
- **WHEN** an `advocate` marks a visible claim as confirmed
- **THEN** the mark is stored and the claim's status is recalculated

#### Scenario: Changing a mark
- **WHEN** a member who confirmed a claim marks it as disputed
- **THEN** their earlier mark is replaced, not added to

#### Scenario: Admirer attempts review
- **WHEN** an `admirer` attempts to mark a claim
- **THEN** the request is refused and no mark is stored

#### Scenario: Marking a claim the member cannot see
- **WHEN** a member attempts to mark a claim that their story access does not let them see
- **THEN** the response is the same as for a claim that does not exist

### Requirement: Claim status follows standing marks
A claim with any standing dispute mark SHALL have status `disputed`. Otherwise a claim with any confirm mark SHALL have status `confirmed`. Otherwise its status SHALL be `proposed`.

#### Scenario: Members disagree
- **WHEN** one member has confirmed a claim and another has disputed it
- **THEN** the claim's status is `disputed`

#### Scenario: Dispute withdrawn
- **WHEN** the only dispute mark on a claim is withdrawn and a confirm mark remains
- **THEN** the claim's status is `confirmed`

### Requirement: Disputed knowledge is not used and is not revived
Disputed claims SHALL be excluded from AI conversation context and from default listings. An entity whose existence is disputed SHALL be excluded together with its claims. Re-extraction SHALL NOT change the status of a claim that carries review marks.

#### Scenario: Disputed claim and AI context
- **WHEN** a claim is `disputed` and a member starts an AI conversation about the legacy
- **THEN** the claim does not contribute to the conversation's context

#### Scenario: Story indexed again after a dispute
- **WHEN** a story is indexed again and extraction produces a claim that members have disputed
- **THEN** the claim stays `disputed`

### Requirement: AI context draws on gathered knowledge
When graph-augmented context is enabled, AI conversations SHALL draw on `proposed` and `confirmed` claims, limited to stories the caller can read, on an instance that has no graph database service.

#### Scenario: Conversation about a related person
- **WHEN** a member asks a persona about the subject's aunt and stories naming her are readable by that member
- **THEN** those stories are eligible for the conversation's context

#### Scenario: Instance without a graph database
- **WHEN** an instance runs with only PostgreSQL and object storage configured
- **THEN** it reports ready, and knowledge gathering, review and graph-augmented context all work

### Requirement: Knowledge follows its stories
When a story is deleted, or edited so that it no longer supports a claim, that story SHALL stop being evidence for the claim. A claim with no remaining evidence SHALL NOT be returned to anyone.

#### Scenario: Only evidence story deleted
- **WHEN** the only story evidencing an entity is deleted
- **THEN** the entity and its claims are no longer returned

#### Scenario: One of two evidence stories deleted
- **WHEN** an entity is evidenced by two stories and one is deleted
- **THEN** the entity is still returned, with the remaining story as its evidence

### Requirement: Deletion removes dependent knowledge
Deleting a legacy SHALL remove all of its entities, claims, evidence and review marks. Deleting an account SHALL remove that member's review marks, recalculate the affected claim statuses, and remove the member's identity from claim provenance.

#### Scenario: Legacy deleted
- **WHEN** a legacy is deleted
- **THEN** none of its entities, claims, evidence or review marks remain

#### Scenario: Account deleted
- **WHEN** a member who confirmed a claim deletes their account
- **THEN** their mark is gone and the claim's status reflects only the remaining marks

### Requirement: Data export includes knowledge
A user's data export SHALL include the claims evidenced by their stories, with entity names, predicates, status and provenance, and the review marks the user has made.

#### Scenario: Export after contributing stories and reviews
- **WHEN** a user who has written stories and reviewed claims requests their data export
- **THEN** the export contains the claims evidenced by those stories and the user's review marks

### Requirement: Existing stories can be backfilled
An operator SHALL be able to gather knowledge from stories saved before this capability existed. Running the backfill again SHALL NOT create duplicate entities, claims or evidence, and SHALL NOT change review marks or statuses.

#### Scenario: Dry run
- **WHEN** an operator runs the backfill in dry-run mode
- **THEN** it reports the stories it would process and writes nothing

#### Scenario: Backfill run twice
- **WHEN** the backfill completes and is then run again over the same stories
- **THEN** the counts of entities, claims and evidence are unchanged and every review mark is intact
