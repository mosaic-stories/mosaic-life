# story-capture Specification

## Purpose
Members can privately turn confirmed page images into author-only draft stories through durable background reading, with source pages, fallback authoring, provenance, and World API access.
## Requirements
### Requirement: A contributor can capture written pages
A member who may add stories to a legacy (`advocate` and above) SHALL be able to create a capture of kind `page` from one to ten confirmed, private page images whose stored upload origin is the route legacy, in the order they give. Other members, and requests naming media the caller did not upload, that are not images, or that are not confirmed, SHALL be refused and SHALL create nothing.

#### Scenario: Three pages of a letter
- **WHEN** an `advocate` creates a page capture from three images they uploaded to the legacy
- **THEN** the capture is created with the pages in that order and is shown as being read

#### Scenario: Private upload has an origin and no gallery entry
- **WHEN** the uploader confirms a private page in A and requests capture through B and then through A
- **THEN** B is refused, A accepts the page, and neither gallery lists it

#### Scenario: Admirer tries to capture
- **WHEN** an `admirer` creates a page capture
- **THEN** the request is refused and no capture or job exists

#### Scenario: Someone else's media
- **WHEN** a member creates a capture naming an image another member uploaded
- **THEN** the request is refused and no capture exists

#### Scenario: Too many pages
- **WHEN** a member creates a capture with eleven pages
- **THEN** the request is refused and no capture exists

### Requirement: A capture is private to its member
Only the member who created a capture SHALL be able to read it, list it or act on it. To anyone else, a capture SHALL be answered as if it did not exist. Creating, reading or progressing a capture SHALL NOT change anything another member can observe of the legacy.

#### Scenario: Another member asks
- **WHEN** a member requests a capture created by another member of the same legacy
- **THEN** the response is the same as for a capture that does not exist

#### Scenario: Another member's snapshot
- **WHEN** a member creates a capture and its reading finishes
- **THEN** another member's conditional snapshot request still answers 304

### Requirement: A read capture becomes an author-only draft
When every page of a capture has been read, the system SHALL create a draft story by the capturing member in the capture's legacy. Its body SHALL be the pages' text in order, tidied only by joining wrapped lines and hyphen-split words, with paragraphs and unclear marks kept and no words changed. The pages SHALL be attached to it as its source, in order. The draft SHALL be visible only to its author until they publish it, and SHALL be gathered like any other story. A capture SHALL produce at most one draft. Its story and source files SHALL retain capture provenance for the private or named-legacy sharing policy even after detachment. Public publication SHALL be refused. A completed job SHALL discard a result whose source or capture was withdrawn.

#### Scenario: Reading finishes
- **WHEN** the reading of a two-page capture finishes
- **THEN** one draft exists, authored by the member, whose body is the two pages' text in order and whose sources are the two pages

#### Scenario: Another member looks for the draft
- **WHEN** another member of the legacy lists the legacy's stories while the captured draft is unpublished
- **THEN** the draft and its pages are not shown to them

#### Scenario: Captured draft loses its attachment
- **WHEN** the author detaches the source and requests public visibility for the captured draft
- **THEN** the service refuses the request and leaves the audience unchanged

#### Scenario: Page text looks like formatting
- **WHEN** a page's text includes characters that would form a link or an image in the story format
- **THEN** the draft shows them as plain text

### Requirement: Nothing is lost when reading is unavailable or fails
When reading is unavailable, a capture SHALL keep its pages and show that it is waiting. When reading fails for good, it SHALL show that the page could not be read. In both cases the member SHALL be able to turn the capture into a draft with the pages attached and an empty body, and SHALL be offered that choice in plain words.

#### Scenario: Write it myself while waiting
- **WHEN** a capture is waiting because reading is off and its member chooses to write it themselves
- **THEN** a draft exists with the pages attached as its source and an empty body, and the capture's reading no longer runs

#### Scenario: Reading failed
- **WHEN** a capture's reading has failed for good
- **THEN** the capture says the page could not be read and offers to write it by hand, without technical detail

### Requirement: Members can see their unfinished captures
A member SHALL be able to list their own captures in a legacy that have not yet become a draft, with each one's state. The legacy page SHALL show a quiet line for them, and SHALL lead to the draft once one exists.

#### Scenario: Member leaves and returns
- **WHEN** a member sends a page capture, leaves the page, and returns to the legacy page while it is still being read
- **THEN** a quiet line says a page is being read and links to its progress

#### Scenario: Draft ready
- **WHEN** the member opens a capture whose draft exists
- **THEN** they are taken to the draft's edit page with the pages beside the text

### Requirement: A failed capture can be tried again
The member SHALL be able to try a failed capture again. Trying again SHALL start a fresh reading with its own attempts, SHALL keep text already read, and SHALL count against the capture limit. A capture that is not failed SHALL refuse it and stay unchanged. For a recording whose draft exists but whose transcript failed, the member SHALL be able to try again from the draft's edit screen as well as from the capture's progress page. The edit screen SHALL offer it only to the member whose capture it is, only while the recording has no transcript, and only when trying again is allowed.

#### Scenario: Trying again after a failure
- **WHEN** a member tries again on a capture whose reading failed after one of three pages
- **THEN** the capture shows it is being read, only the two unread pages are read, and one draft results

#### Scenario: Trying again while reading
- **WHEN** a member tries again on a capture that is still being read
- **THEN** the request is refused and the capture is unchanged

#### Scenario: Trying again from the draft
- **WHEN** a member opens the draft of a recording whose transcript failed and chooses to transcribe again
- **THEN** the screen says the recording is being written down, the member can keep working, and the transcript appears beside the recording when it is made

#### Scenario: Draft text is kept
- **WHEN** the member has written text in the draft before the second transcription finishes
- **THEN** the transcript appears beside the recording and the member's text is not replaced

#### Scenario: A recording with a transcript
- **WHEN** a member opens the draft of a recording that has a transcript
- **THEN** no transcribe-again action is shown

#### Scenario: Someone else's draft or a reader
- **WHEN** another member or a reader views the recording
- **THEN** no transcribe-again action is shown

#### Scenario: Transcription fails again
- **WHEN** the second transcription also fails
- **THEN** the screen says so in plain words and offers to try again

### Requirement: A capture can answer a question
A capture SHALL be able to name one of the member's open questions in its legacy. Its draft SHALL then begin with the question as a quote, and the question SHALL be recorded as answered by that draft when it is made, if it is still open. A capture naming a question that is not one of the member's open questions SHALL be refused.

#### Scenario: Answering a question with a capture
- **WHEN** a member creates a capture naming an open question and its reading finishes
- **THEN** the draft begins with the question as a quote, and the question is no longer offered to that member

### Requirement: A capture can name its teller
When story tellers are available, a capture SHALL accept the same teller choice a story accepts, and its draft SHALL carry that teller under the same rules. Before tellers are available, the choice SHALL be accepted and ignored. A choice the rules refuse at draft time SHALL leave the draft without a teller rather than fail the capture.

#### Scenario: A letter written by the subject
- **WHEN** a member captures a letter and chooses the legacy's subject as the teller
- **THEN** the draft is told by the subject

### Requirement: Capture is part of the World API
Creating a capture, reading one, listing one's unfinished captures, drafting one by hand, trying one again, and reading a media item's derived text SHALL be World API operations, named and marked experimental in the published document. They SHALL follow the shared World access decision. The web app SHALL use them only through the generated client.

#### Scenario: A client that is not a browser
- **WHEN** a client uploads page images through the World upload operations, creates a capture and polls it
- **THEN** it learns the draft's identifier when reading finishes, without using any route outside `/api/world/v1`

### Requirement: Captures follow the member's data
A member's data export SHALL include their captures with their state, pages and draft. Deleting a member's account or the capture's legacy SHALL delete its captures and their jobs. Deleting the draft SHALL leave the capture and its pages, with no draft.

#### Scenario: Draft deleted
- **WHEN** the member deletes the draft made from a capture
- **THEN** the capture remains with no draft, and its pages and their text remain with their owner

#### Scenario: Export
- **WHEN** a member exports their data
- **THEN** the export lists each capture with its kind, state, pages in order and draft identifier

### Requirement: A member can find the capture that made a story
The member SHALL be able to list their own captures in a legacy narrowed to the one that made a given story. The narrowed list SHALL contain at most that one capture, SHALL never contain another member's capture, and SHALL be empty for a story that was not made from one of the member's captures.

#### Scenario: Finding the capture of an older draft
- **WHEN** a member whose legacy has more than twenty captures asks for the capture that made their oldest draft
- **THEN** that capture is returned

#### Scenario: Another member's story
- **WHEN** a member asks for the capture behind a story made by someone else's capture
- **THEN** the list is empty

