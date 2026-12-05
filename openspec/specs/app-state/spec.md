# app-state Specification

## Purpose

Per-app documents kept for a legacy, outside the knowledge layer: scopes, permissions, versioned writes, limits, separation from knowledge, export and deletion.

## Requirements

### Requirement: Apps keep documents for a legacy
A registered app SHALL be able to store, read, replace and remove JSON documents for a legacy under a key. A document SHALL be either shared by the legacy's members or private to one member.

#### Scenario: Shared document
- **WHEN** a member allowed to write shared state stores a document under a key and another member reads that key
- **THEN** the second member receives the document

#### Scenario: Private document
- **WHEN** a member stores a private document under a key and another member reads the same key in their own private scope
- **THEN** the second member receives nothing, and the first member's document is unchanged

#### Scenario: Removing a document
- **WHEN** a member removes a document they are allowed to write
- **THEN** a later read of that key reports that no document exists

### Requirement: Only registered apps hold state
Requests naming an app that is not registered SHALL be refused, and nothing SHALL be stored.

#### Scenario: Unknown app
- **WHEN** a member stores a document for an app identifier that is not registered
- **THEN** the response is 404 and no document is stored

### Requirement: App state follows legacy membership and role
Only members of a legacy SHALL read or write its app state. Every member SHALL be able to read shared documents and to read and write their own private documents. Writing or removing a shared document SHALL require role `advocate` or above.

#### Scenario: Non-member
- **WHEN** a signed-in user who is not a member reads or writes a legacy's app state
- **THEN** the request is refused and no document is disclosed or stored

#### Scenario: Admirer writes shared state
- **WHEN** an `admirer` writes a shared document
- **THEN** the request is refused and the document is unchanged

#### Scenario: Admirer writes private state
- **WHEN** an `admirer` stores a private document
- **THEN** the document is stored and only that member can read it

### Requirement: A member's documents can be listed
A member SHALL be able to list the documents they may read for one app and legacy: every shared document and their own private documents, each with its scope, key and version. The list SHALL NOT include other members' private documents.

#### Scenario: Listing
- **WHEN** a member lists an app's documents for a legacy where two members each hold a private document and one shared document exists
- **THEN** the list contains the shared document and that member's own private document only

### Requirement: Writes are versioned
Every document SHALL carry a version that changes on each write. A write that states the version it was based on SHALL be refused with 412 when the stored version differs. A write that asks to create only SHALL be refused when the document already exists.

#### Scenario: Stale write
- **WHEN** two members read a shared document at the same version and both write it stating that version
- **THEN** the first write succeeds and the second is refused with 412, leaving the first member's document in place

#### Scenario: Create only
- **WHEN** a client writes a document asking to create only and a document already exists under that key
- **THEN** the write is refused and the existing document is unchanged

### Requirement: App state is bounded
The service SHALL refuse a document larger than the size limit and SHALL refuse a new document when the app already holds the maximum number for that legacy and owner.

#### Scenario: Oversized document
- **WHEN** a member stores a document larger than the size limit
- **THEN** the response is 413 and nothing is stored

#### Scenario: Too many documents
- **WHEN** an app already holds the maximum number of private documents for a member in a legacy and stores one more under a new key
- **THEN** the write is refused and the existing documents are unchanged

### Requirement: App state never changes knowledge
Writing, replacing or removing app state SHALL NOT create, change or remove any entity, claim, evidence or review mark, and SHALL NOT change the legacy's snapshot. Removing every app-state document SHALL leave the legacy's knowledge intact.

#### Scenario: State write and the snapshot
- **WHEN** a member stores a document that mentions entity identifiers and then repeats a conditional snapshot request
- **THEN** the snapshot is reported unchanged

#### Scenario: All app state removed
- **WHEN** every app-state document for a legacy is removed
- **THEN** the legacy's entities, claims, evidence and review marks are unchanged

### Requirement: App-state changes are announced to those who can read them
A write or removal of a shared document SHALL be announced on the legacy's event stream to its members. A write or removal of a private document SHALL be announced only to the member who owns it.

#### Scenario: Shared document written
- **WHEN** a member writes a shared document while another member is subscribed to the legacy's events
- **THEN** the subscriber receives a `state.updated` event naming the app and key

#### Scenario: Private document written
- **WHEN** a member writes a private document while another member is subscribed
- **THEN** the other member receives no event

### Requirement: Data export includes app state
A user's data export SHALL include their own private documents from every legacy and the shared documents of legacies they created, each with its app, legacy, key, value and version.

#### Scenario: Export after using an app
- **WHEN** a user who holds private documents in a legacy requests their data export
- **THEN** the export contains those documents under an `apps` section

### Requirement: Deletion removes app state
Deleting a legacy SHALL remove all of its app state. Deleting an account SHALL remove that member's private documents in every legacy, and SHALL remove their identity from shared documents they last wrote while leaving those documents in place.

#### Scenario: Legacy deleted
- **WHEN** a legacy is deleted
- **THEN** none of its shared or private documents remain

#### Scenario: Account deleted
- **WHEN** a member who holds private documents and last wrote a shared document deletes their account
- **THEN** their private documents are gone and the shared document remains without naming them
