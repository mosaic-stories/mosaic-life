# resumable-media-upload Specification

## Purpose
Large sources, and all audio, upload in parts directly to storage through the World API, resume from what was received, stay limited to the uploader and their kind's limits, and are cleaned up when left unfinished.
## Requirements
### Requirement: A large source uploads in parts
The World API SHALL let a contributor upload a source larger than a single-request upload allows by sending it in parts directly to storage. Starting the upload SHALL return the media identifier, the part size and the number of parts. The client SHALL be able to request upload addresses for any parts it has not yet sent. Completing the upload SHALL assemble the parts into one stored object. Audio sources SHALL always use this flow.

#### Scenario: Uploading a 300 MB recording
- **WHEN** a contributor starts an upload for a 300 MB audio file, sends every part and completes the upload
- **THEN** the source is stored as one object of 300 MB and the response confirms the media item

#### Scenario: Part addresses are requested in batches
- **WHEN** a client asks for upload addresses for parts 1 to 10 of an upload it started
- **THEN** it receives ten addresses, each valid for a limited time, and no address for any other part

### Requirement: An interrupted upload resumes from what was received
A client SHALL be able to read which parts of an unfinished upload storage has already received, with each part's size, and continue by sending only the missing parts. An upload SHALL remain resumable for at least 24 hours after it was started.

#### Scenario: Connection drops halfway
- **WHEN** a client has sent 30 of 60 parts, loses its connection, reconnects and reads the upload's progress
- **THEN** the progress lists the 30 received parts, and after sending the other 30 and completing, the stored object is whole

#### Scenario: The page is reloaded
- **WHEN** a member reloads the page during an upload and chooses the same file again
- **THEN** the upload continues from the parts already received rather than starting over

### Requirement: Only the uploader can continue an upload
Reading progress, requesting part addresses, completing and aborting an upload SHALL be allowed only to the member who started it. Anyone else SHALL be answered as if the upload did not exist.

#### Scenario: Another member tries to complete
- **WHEN** a member of the same legacy calls complete on an upload someone else started
- **THEN** the request is refused as not found and the upload is unchanged

### Requirement: Uploads are limited by kind
Each kind of source SHALL have its own size limit, and audio SHALL also have a length limit. Both limits SHALL be instance settings. Images SHALL keep their current 10 MB limit. Audio SHALL default to 500 MB and two hours. An upload whose declared size exceeds its kind's limit SHALL be refused before any part is sent. A recording longer than the length limit SHALL be refused at completion and its object removed.

#### Scenario: Declared too large
- **WHEN** a contributor starts an audio upload declaring 600 MB on an instance with the default limit
- **THEN** the request is refused with a message stating the limit, and no media item is created

#### Scenario: Recording too long
- **WHEN** a contributor completes an upload of a three-hour recording on an instance with the default limit
- **THEN** completion is refused with a message stating the length limit, and the stored object is removed

### Requirement: Unfinished uploads are cleaned up
An upload the client aborts SHALL release its stored parts and remove its media item. An upload left unfinished SHALL have its stored parts released by storage within 7 days, and its media item removed within 7 days. A media item that was never completed SHALL NOT appear in any list, snapshot or export.

#### Scenario: Member cancels
- **WHEN** a member cancels an upload in progress
- **THEN** its parts are released and no media item remains

#### Scenario: Abandoned upload
- **WHEN** an upload is started and never completed or aborted
- **THEN** after 7 days neither its parts nor its media item remain, and in the meantime it appears in no list

### Requirement: Uploads in parts work with local storage
A self-hosted instance using the local storage backend SHALL support the same start, part, progress, complete and abort operations with the same results.

#### Scenario: Self-hosted recording
- **WHEN** a member on an instance with `STORAGE_BACKEND=local` uploads a recording in parts
- **THEN** the upload completes and the recording plays back, as it does with S3 storage

### Requirement: Upload operations are part of the published contract
The operations to start an upload in parts, request part addresses, read progress, complete and abort SHALL be World API operations with stable names, marked experimental, and present in the generated client.

#### Scenario: Contract regenerated
- **WHEN** the World API document is generated
- **THEN** it lists the upload-in-parts operations, each with a stable name and an experimental marking
