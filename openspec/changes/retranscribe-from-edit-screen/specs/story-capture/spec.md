## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: A member can find the capture that made a story
The member SHALL be able to list their own captures in a legacy narrowed to the one that made a given story. The narrowed list SHALL contain at most that one capture, SHALL never contain another member's capture, and SHALL be empty for a story that was not made from one of the member's captures.

#### Scenario: Finding the capture of an older draft
- **WHEN** a member whose legacy has more than twenty captures asks for the capture that made their oldest draft
- **THEN** that capture is returned

#### Scenario: Another member's story
- **WHEN** a member asks for the capture behind a story made by someone else's capture
- **THEN** the list is empty
