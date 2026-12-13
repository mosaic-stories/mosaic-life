# recording-ui Specification

## Purpose
The web app lets members record a story in the browser or upload an audio file, survive interruptions and resume uploads, wait calmly for the draft, and listen to a recording beside its timed transcript.
## Requirements
### Requirement: Recording a story in the browser
The web app SHALL offer "Record a story" beside the other capture entries for members who can contribute to a legacy. It SHALL ask for the recording confirmation before asking for the microphone. While recording, it SHALL show elapsed time and a level indicator, and offer pause, resume and stop. After stopping, the member SHALL be able to listen back, then keep the recording or discard it. Nothing SHALL be uploaded before the member keeps it.

#### Scenario: Member records
- **WHEN** a member confirms, allows the microphone, records two minutes, stops and keeps the recording
- **THEN** the recording uploads, the capture starts, and the member sees that the draft is being prepared

#### Scenario: Member discards
- **WHEN** a member stops a recording and discards it
- **THEN** nothing is uploaded and nothing is kept on the device

#### Scenario: No microphone
- **WHEN** the browser refuses or lacks a microphone
- **THEN** the page explains calmly and offers "Upload a recording" instead

### Requirement: A recording survives an interrupted page
While recording, the web app SHALL save what it has recorded on the device at least every 10 seconds. When the member returns to the legacy after the page closed or crashed mid-recording, the web app SHALL offer the saved recording to listen to, keep or discard. A kept or discarded recording SHALL be removed from the device once it is uploaded or discarded.

#### Scenario: Tab closed mid-recording
- **WHEN** a member's tab closes after eight minutes of recording and they open the legacy again
- **THEN** the page offers the eight minutes that were saved

### Requirement: Uploading a recording file
The web app SHALL offer "Upload a recording", accepting the audio types the instance allows. It SHALL ask for the recording confirmation first. It SHALL check the file's type and size before uploading and explain the limits calmly when a file is outside them.

#### Scenario: Supported file
- **WHEN** a member confirms and chooses a 120 MB M4A file
- **THEN** it uploads in parts and a recording capture starts

#### Scenario: Unsupported file
- **WHEN** a member chooses a video file
- **THEN** the page explains which audio files it accepts and uploads nothing

### Requirement: Upload progress and resume
During an upload the web app SHALL show progress by the share of bytes sent, in calm words. A dropped connection SHALL pause the upload and resume it automatically when the connection returns. A failed part SHALL be retried before the member is asked to do anything. The member SHALL be able to cancel.

#### Scenario: Wi-Fi drops on a phone
- **WHEN** a phone loses its connection halfway through uploading a recording and regains it a minute later
- **THEN** the upload continues from where it stopped and completes without the member choosing anything

### Requirement: Recording on a phone
On mobile Safari and mobile Chrome while online, recording SHALL work as on a desktop browser. While recording, the web app SHALL ask the device to keep the screen awake where the browser allows it. It SHALL tell the member, once, to keep the page open while recording.

#### Scenario: Recording on an iPhone
- **WHEN** a member records five minutes on an iPhone in Safari and keeps the recording
- **THEN** it uploads and becomes a draft, as on a laptop

### Requirement: Waiting for the draft
After the upload completes, the web app SHALL say the draft is being prepared and that the member may leave. When the capture completes, the web app SHALL open the draft or offer to open it. When no transcript was made, the page SHALL say so in words a member can read and still open the draft with the recording beside it.

#### Scenario: Member waits
- **WHEN** a member stays on the page until transcription completes
- **THEN** the page offers to open the draft, which shows the tidied text with the recording beside it

#### Scenario: Member leaves and returns
- **WHEN** a member leaves during transcription and later opens their drafts
- **THEN** the draft is there with the recording attached

### Requirement: Listening with the transcript
Wherever an attached recording is shown, on the edit page beside the text and on the reading page, the web app SHALL show a player and the recording's transcript. The transcript SHALL show speakers as "Speaker 1", "Speaker 2" when the transcript has labels. Choosing a line SHALL play from that line, and the line playing SHALL be marked. Playback SHALL keep working after the player has been open longer than a media link's lifetime.

#### Scenario: Jumping to a line
- **WHEN** a reader chooses a line twelve minutes into the transcript
- **THEN** playback starts at that line and the line is marked as playing

#### Scenario: Long listening session
- **WHEN** a reader pauses a recording for 30 minutes and then plays and seeks
- **THEN** playback resumes without an error

### Requirement: Calm capture copy
Recording and upload screens SHALL use the product's warm register. They SHALL NOT show error codes, countdowns or urgency. Limits SHALL be stated plainly, for example "Recordings can be up to 2 hours long."

#### Scenario: Over the length limit
- **WHEN** a member's recording reaches the instance's length limit
- **THEN** recording stops, the page says recordings can be up to that length, and the recording so far is kept for the member to listen to or keep
