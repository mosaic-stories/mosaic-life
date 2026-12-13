# person-records Specification

## Purpose

Person records for people named on stories: who can see a person without an account, how matching for new legacies is limited to discoverable legacy subjects, how a member is linked to one record, how names are corrected, when records are removed, and what the data export carries.

## Requirements

### Requirement: People without accounts are visible only where they were used
A person record that is not a legacy's subject and is not linked to an account SHALL be visible to a caller only:
- as the teller of a story the caller can read;
- as a person tagged in a photo the caller can see;
- as a record the caller created.

No operation SHALL list, search or match such records outside those uses.

#### Scenario: Teller of a story the caller cannot read
- **WHEN** Rose Walsh is named only on another member's `personal` story
- **THEN** no read available to the caller returns Rose Walsh, by name or by identifier

#### Scenario: Teller of a readable story
- **WHEN** Rose Walsh is the teller of a `private` published story the caller can read
- **THEN** the caller sees her name on that story and in the legacy's people read

### Requirement: Matching for new legacies covers only legacy subjects
Matching SHALL return subjects only through legacies discoverable by the caller. Private legacy subjects SHALL be excluded from broader matching by default for existing and new legacies. An authorized legacy manager MAY explicitly enable or withdraw wider subject discovery. Matching, counts, related legacy suggestions and creation using a person identifier SHALL use the same caller-scoped discovery rule. Discovery SHALL grant no content access.

#### Scenario: Teller with the same name
- **WHEN** a signed-in user matches the name "Rose Walsh" while a person of that name exists only as a teller
- **THEN** no candidate is returned for her

#### Scenario: Person tagged in a photo
- **WHEN** a person exists only as a tag on a photo, and a signed-in user matches their exact name
- **THEN** no candidate is returned for them

#### Scenario: Legacy about a teller's identifier
- **WHEN** a user creates a legacy giving the identifier of a person who is only a teller
- **THEN** the request is refused as if the person did not exist, and no legacy is created

#### Scenario: Private subject outside the caller's grants
- **WHEN** an outsider searches for a private subject whose family has not opted in or supplies their identifier to legacy creation
- **THEN** matching omits that person and creation responds as for an unknown identifier

#### Scenario: Family changes discovery
- **WHEN** a manager enables broader discovery for their private legacy
- **THEN** another signed-in family can match the subject's name and years but cannot read stories or files through the match
- **WHEN** the manager withdraws the opt-in
- **THEN** subsequent matching and creation use only the caller's remaining grants

#### Scenario: One subject belongs to two legacies
- **WHEN** only one association is discoverable by the caller
- **THEN** the candidate is counted once and the hidden legacy is absent from suggestions

### Requirement: A member is linked to one person record
A member SHALL have at most one person record linked to their account. It SHALL be created the first time they are named as a teller and reused after that. A linked record SHALL show the member's current name. Linking SHALL be invisible to the member and SHALL grant nothing.

#### Scenario: Named twice
- **WHEN** a member is named as teller on two stories in different legacies
- **THEN** both stories name the same person record, linked to that member

### Requirement: Correcting a person's name
The member who created a person without an account SHALL be able to correct its name while no story or photo of anyone else uses it. Once someone else uses it, the name SHALL NOT be changed through that member. Other members SHALL NOT be able to change it.

#### Scenario: Creator fixes a typo
- **WHEN** the creator renames "Rose Walch" to "Rose Walsh" and only their own stories name her
- **THEN** every story naming her shows "Rose Walsh"

#### Scenario: Someone else also named her
- **WHEN** another member's story also names the record and the creator tries to rename it
- **THEN** the request is refused and the name is unchanged

### Requirement: A person without an account is removed when nothing uses them
A person record that is not linked to an account SHALL be removed in the same step that removes its last use. Uses are being a story's teller, being tagged in a photo, being a legacy's subject, and backing a knowledge entity.

#### Scenario: Last story deleted
- **WHEN** the only story naming Rose Walsh is deleted
- **THEN** her person record no longer exists

#### Scenario: Teller changed but photo tag remains
- **WHEN** the author changes a story's teller away from Rose Walsh, and she is still tagged in a photo
- **THEN** her person record remains

### Requirement: Deleting an account removes the member's person record
When a member deletes their account, their linked person record SHALL be removed and every story naming them as teller SHALL have no teller. If that person is the subject of a legacy, the record SHALL instead be kept and unlinked from the deleted account.

#### Scenario: Member named on another's story
- **WHEN** a member named as teller on another member's story deletes their account
- **THEN** that story has no teller and shows only its author

#### Scenario: Member who is a legacy's subject
- **WHEN** a member who is also the subject of a legacy deletes their account
- **THEN** the legacy still has its subject, whose record is no longer linked to any account

### Requirement: The export carries tellers and the person records a member created
The data export SHALL include, for each exported story, its teller (identifier, kind and name) and the confirmation the author gave. It SHALL include a `people` section listing the person records the member created, with their names and creation times. It SHALL NOT include person records the member did not create, apart from the tellers named on their own stories.

#### Scenario: Export after naming Rose
- **WHEN** a member who created Rose Walsh and named her on a story requests an export
- **THEN** the story entry names Rose Walsh as teller with the confirmation, and the `people` section lists her record
