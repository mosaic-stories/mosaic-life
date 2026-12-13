# story-tellers Specification

## Purpose

A story's optional teller: who may be named, the confirmation needed to name a person without an account, how a named member is told and can remove their name, how the teller is shown and filtered, the World API read of who may be named in a legacy, and how a person without an account can request privacy review.

## Requirements

### Requirement: A story may name its teller
A story SHALL carry an optional teller: the person whose telling it is. A story with no teller SHALL be treated everywhere as told by its author. Only the author SHALL set, change or clear the teller, through the same create and update operations as the story's other fields.

#### Scenario: Author names a teller
- **WHEN** the author of a story sets its teller to the legacy's subject
- **THEN** the story's detail and summaries name the subject as teller and the author as the one who added it

#### Scenario: No teller
- **WHEN** a story is saved without a teller
- **THEN** the story's detail and summaries name no teller, and the author is shown as its teller

#### Scenario: Non-author tries to set a teller
- **WHEN** a member who is not the author updates a story's teller
- **THEN** the request is refused as any other non-author edit is, and the teller is unchanged

### Requirement: Who may be named as teller
The author SHALL be able to name as teller only:
- the subject of a legacy the story belongs to;
- a non-pending member of a legacy the story belongs to;
- a person without an account whom the author created, or who is already used in one of those legacies in a way the author can see (as the teller of a story the author can read, or tagged in a photo the author can see);
- a new person without an account, named by the author in the same request.

Any other choice SHALL be refused with a client error and the story SHALL be unchanged.

#### Scenario: Member of another legacy
- **WHEN** the author names as teller a user who is not a member of any of the story's legacies
- **THEN** the request is refused and the story's teller is unchanged

#### Scenario: Person known only from a story the author cannot read
- **WHEN** a person without an account is the teller only of another member's `personal` story, and the author tries to name that person on their own story
- **THEN** the request is refused as if the person did not exist

#### Scenario: New person
- **WHEN** the author names a new person "Rose Walsh" with the required confirmation
- **THEN** a person record named "Rose Walsh" is created and becomes the story's teller

### Requirement: Naming a teller grants nothing
Naming a person as teller SHALL NOT change who can read, edit, delete or respond to the story. A teller who is a member SHALL have exactly the access their membership already gives. A person without an account SHALL gain no access of any kind.

#### Scenario: Member named on a personal story
- **WHEN** the author names a member as teller of the author's `personal` story
- **THEN** that member still cannot read the story

#### Scenario: Teller cannot edit
- **WHEN** a member who is the story's teller, and not its author, tries to change its content or title
- **THEN** the request is refused and the story is unchanged

### Requirement: Naming a person without an account needs a confirmation
When the author names a person without an account, including a legacy subject, the request SHALL include the author's confirmation that the person knows their words are kept here, or that the person has died. A request without it SHALL be refused with a client error. The confirmation, who made it and when SHALL be stored with the story and shown to the author.

#### Scenario: Missing confirmation
- **WHEN** the author names a new person without an account and sends no confirmation
- **THEN** the request is refused and no person record is created

#### Scenario: Legacy subject without an account
- **WHEN** the author names a legacy subject without an account and omits the confirmation
- **THEN** the request is refused and the teller is unchanged

### Requirement: A member who is named is told and can remove their name
A member named as teller SHALL receive one notification when the story first becomes readable to them. A member who is the story's teller and can read it SHALL be able to remove their name. Removing it SHALL clear the teller, notify the author, and prevent the author from naming that member on that story again. The member SHALL NOT be able to change the teller to anyone else.

#### Scenario: Named on a published private story
- **WHEN** the author publishes a `private` story naming a fellow member as teller
- **THEN** that member receives one notification linking to the story

#### Scenario: Named on a draft
- **WHEN** the author names a member as teller of a draft
- **THEN** no notification is sent until the story is published and readable by that member

#### Scenario: Access granted later
- **WHEN** a published story naming a member becomes readable through a membership or link change without a story edit
- **THEN** the named member receives a single notice

#### Scenario: Member removes their name
- **WHEN** the named member removes their name from the story
- **THEN** the story has no teller, the author is notified, and an attempt by the author to name that member again on that story is refused

### Requirement: The teller is shown wherever the author is shown
Every surface that shows a story's author SHALL show its teller with the same prominence when the story has one, in the form "Told by {teller} · added by {author}". When the teller is the author, or there is none, the surface SHALL show the author as today. A teller's name SHALL be the linked member's current name for a member, the legacy's name for a legacy's subject, and the record's name otherwise. A teller SHALL be shown as a legacy's subject only through a legacy of the story that the viewer may know: a public legacy, or one they are a non-pending member of.

#### Scenario: Story card
- **WHEN** a story told by Rose Walsh and added by Joe Hewitt appears in the legacy's story list, on Overview or in recently viewed stories
- **THEN** each card reads "Told by Rose Walsh · added by Joe Hewitt"

#### Scenario: Member renames themselves
- **WHEN** a member named as teller changes their display name
- **THEN** stories naming them show the new name

#### Scenario: Subject of a private legacy the viewer is not in
- **WHEN** a public story belongs to a public legacy and to a private legacy whose subject is the story's teller, and a visitor or a non-member reads it
- **THEN** the teller is shown by the person's own name, not the private legacy's name

### Requirement: A legacy's stories can be filtered by teller
The legacy's story list SHALL offer a filter by teller, listing the tellers of the stories the viewer can read there. Filtering by a member SHALL include stories that name them as teller and stories they wrote with no teller.

#### Scenario: Filter by a member
- **WHEN** a viewer filters by a member who wrote two stories with no teller and is named as teller on a third
- **THEN** all three stories are listed and no others

#### Scenario: Filter by a person without an account
- **WHEN** a viewer filters by Rose Walsh
- **THEN** only the stories naming Rose Walsh as teller that the viewer can read are listed

### Requirement: Members can read who may be named in a legacy
The World API SHALL offer a read, for one legacy, of the people the caller may name as teller there. It SHALL list:
- the legacy's subject;
- its non-pending members;
- the people without accounts the caller can see in that legacy under `person-records`.

Each entry SHALL say which of those it is. Only members who may add stories (`advocate` and above) SHALL receive entries; other members SHALL receive an empty list.

#### Scenario: Advocate reads people
- **WHEN** an `advocate` reads the people of a legacy where another member named Rose Walsh on a `private` published story
- **THEN** the list contains the subject, the legacy's members and Rose Walsh, each marked with its kind

#### Scenario: Admirer reads people
- **WHEN** an `admirer` reads the people of a legacy
- **THEN** the list is empty

### Requirement: A person can request privacy review without an account
The public site SHALL provide a contact for byline correction or removal, redaction of words and source withdrawal without requiring sign-in. The reviewer SHALL privately verify the requester and their relationship to the material, consider the contributions of others and communicate the outcome privately.

#### Scenario: Someone objects to their words in an interview
- **WHEN** a person without an account requests redaction through the public contact
- **THEN** they can request review without access to the story, and the intake response neither discloses private content nor removes another contributor's work automatically
