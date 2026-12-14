# recording-capture Specification

## Purpose
Members can turn a recording or audio file, made with the recorder's confirmation, into a private author-only draft through durable background transcription, keeping the audio and its faithful transcript with the story, recording transcription use, and offering it through the World API.
## Requirements
### Requirement: Recording requires the recorder's confirmation
Before an audio source is stored, the member SHALL confirm either that everyone whose voice is in the recording knows it is being kept, or that the person recorded has died. An audio upload without that confirmation SHALL be refused, and nothing SHALL be stored. The confirmation SHALL be kept with the source: who confirmed it, when, which of the two they confirmed, and which wording version. It SHALL appear in that member's data export. When the capture names the recorded person as the story's teller and that teller needs a confirmation, the recording's confirmation SHALL serve as the teller's, and the member SHALL NOT be asked again.

#### Scenario: No confirmation
- **WHEN** a client starts an audio upload without a recording confirmation
- **THEN** the request is refused as invalid and no media item or stored object exists

#### Scenario: Confirmed recording
- **WHEN** a member confirms and uploads a recording of their grandmother
- **THEN** the source records the member, the time and the wording version of the confirmation

#### Scenario: Export
- **WHEN** the member requests a data export
- **THEN** the recording's entry includes its confirmation

#### Scenario: Recorded grandmother named as teller
- **WHEN** a member confirms that everyone recorded knows, records their grandmother Rose, who has no account, and names Rose as the teller in the capture
- **THEN** the draft is told by Rose with the teller confirmation "knows" taken from the recording, and the member was asked to confirm once

#### Scenario: Old recording of someone who has died
- **WHEN** a member uploads a tape of their late grandfather, confirms that the person recorded has died, and names him as the teller
- **THEN** the source records that confirmation and the draft's teller confirmation is "deceased"

### Requirement: A recording becomes a draft
When a recording capture's source is stored and transcribed, the system SHALL create a `draft` story for the capturing member in the capture's legacy. The recording SHALL be attached to it as its source, covering the whole recording. The draft SHALL be readable only by its author until the author changes it. The capture SHALL report the draft's identifier.

#### Scenario: Recording finishes
- **WHEN** a member records a story in Karen's legacy and transcription completes
- **THEN** a draft authored by that member exists in Karen's legacy with the recording attached as its source, and the capture names it

#### Scenario: Another member looks
- **WHEN** another member of Karen's legacy tries to open the draft or its recording
- **THEN** both are refused, as for any other author's draft

### Requirement: The transcript is kept faithfully with the recording
The transcript SHALL be stored as derived text of kind `transcript` on the source. It SHALL carry the language, the provider and model that produced it, and timed segments. Each segment SHALL carry its start and end within the whole recording and a speaker label when the provider gives one. The transcript SHALL say only what was said. It SHALL be readable by whoever can read the recording, and SHALL NOT change when the draft is edited.

#### Scenario: Two voices
- **WHEN** a recording of a member interviewing their grandfather is transcribed by a provider that labels speakers
- **THEN** the transcript's segments carry two distinct speaker labels and times within the recording

#### Scenario: Draft edited
- **WHEN** the author rewrites the draft's opening paragraph
- **THEN** the recording's transcript is unchanged

### Requirement: The draft is the teller's words, lightly tidied
The draft's body SHALL be the transcript with filler words removed, sentences punctuated and paragraphs formed, keeping the teller's words, order and meaning. It SHALL NOT add facts, summarize or reorder. When no language model is available, the draft's body SHALL be the transcript itself, in paragraphs by segment. When the capture answers a question, the draft SHALL begin with the question as a quote.

#### Scenario: Tidied draft
- **WHEN** a transcript reads "so um the the kitchen was always, you know, yellow"
- **THEN** the draft reads in the teller's words, such as "So the kitchen was always yellow."

#### Scenario: No model configured
- **WHEN** an instance has transcription but no language model provider
- **THEN** the draft's body is the transcript text in paragraphs

### Requirement: Nothing is lost for lack of transcription
With no transcription provider configured, or when transcription fails after its retries, the recording SHALL still be stored, and the capture SHALL still create the draft with the recording attached and an empty body (or the question quote). The capture SHALL state that no transcript was made and why, in words a member can read.

#### Scenario: Instance without transcription
- **WHEN** a member records a story on an instance whose transcription provider is `none`
- **THEN** a draft with the recording attached and an empty body is created, and the capture says transcription is not available on this instance

#### Scenario: Provider keeps failing
- **WHEN** transcription fails on every retry
- **THEN** the draft is created with the recording attached, the capture says the recording could not be written down, and the member can ask to try again

### Requirement: Transcription retries safely
A transcription that fails for a reason that may pass SHALL be retried with growing delays, up to a fixed number of attempts. A retry SHALL NOT create a second transcript or a second draft. A member SHALL be able to ask for a failed transcription to be tried again. When it then succeeds, the transcript SHALL be stored, and the draft SHALL be filled only if the member has not yet written in it.

#### Scenario: Deploy during transcription
- **WHEN** core-api restarts while a transcription is running
- **THEN** the transcription runs again after the restart and the capture ends with one transcript and one draft

#### Scenario: Try again after the draft was written in
- **WHEN** a member has typed in the empty draft and then asks for transcription again, which succeeds
- **THEN** the transcript is stored with the recording, and the member's text is unchanged

### Requirement: Long recordings are transcribed whole
A recording up to the instance's length limit SHALL be transcribed in full, whatever the provider's own per-request limits. Segment times SHALL be relative to the start of the whole recording.

#### Scenario: Ninety-minute recording on a self-hosted endpoint
- **WHEN** a ninety-minute recording is transcribed by a Whisper-compatible endpoint that accepts 25 MB per request
- **THEN** the transcript covers the whole recording and its last segment ends near ninety minutes

### Requirement: Transcription use is recorded
Each completed transcription SHALL write one usage row naming the member who captured the recording, the legacy, the operation, the provider and model, the seconds of audio and whose key paid. Tidying the draft SHALL write its own usage row in tokens. Nothing SHALL be refused on the basis of these rows in this change.

#### Scenario: Thirty-minute recording
- **WHEN** a thirty-minute recording is transcribed and tidied
- **THEN** one usage row records 1,800 seconds of audio for that member and legacy, and another records the tidying tokens

### Requirement: A recording can answer a question
A recording capture SHALL be able to name a question. When the capture creates its draft and that question is still open for the member, the system SHALL record the question as answered by the member with that draft. When the question is no longer open, the capture SHALL still complete and SHALL record nothing.

#### Scenario: Saying it out loud
- **WHEN** a member records an answer to "Where did Karen call home?" and the draft is created
- **THEN** the question is no longer offered to that member, and the draft begins with the question as a quote

#### Scenario: Answered elsewhere meanwhile
- **WHEN** the member answered the same question by writing while the recording was being transcribed
- **THEN** the capture completes with its draft and no second response is recorded

### Requirement: Recording captures are part of the published contract
Creating a capture of kind `recording` SHALL accept the source, an optional question and an optional teller in the same form story creation accepts. Reading a capture SHALL report its status, whether a transcript was made and why not, and its draft. The transcript SHALL be readable through the World API's read of a source's derived text. These SHALL be World API operations in the generated client.

#### Scenario: Client polls a recording capture
- **WHEN** a client creates a recording capture and reads it until it completes
- **THEN** the final read names the draft and states whether a transcript was made
