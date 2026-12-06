## MODIFIED Requirements

### Requirement: Uploaded media size is verified against the declared and allowed size
The system SHALL verify, at upload-confirmation or upload-completion time, that the actual size of the stored object matches the size the client declared when the upload started and does not exceed the configured maximum upload size for the media's kind, independent of the client-supplied `size_bytes` value used at the start. This SHALL hold for single-request uploads and for uploads sent in parts. For audio, the system SHALL also verify that the stored object is audio of an allowed type and no longer than the configured length limit. An object that fails any check SHALL be removed from storage, and its media record SHALL NOT be confirmed.

#### Scenario: Confirming an upload whose stored object exceeds the maximum allowed size
- **WHEN** a client calls the upload-confirmation endpoint for a media item whose stored object size exceeds the configured maximum upload size for its kind
- **THEN** the system SHALL reject the confirmation with a client error, SHALL remove the oversized object from storage, and SHALL NOT mark the media record as confirmed

#### Scenario: Confirming an upload whose stored object is within limits
- **WHEN** a client calls the upload-confirmation endpoint for a media item whose stored object exists and its size is within the configured maximum upload size for its kind
- **THEN** the system SHALL mark the media record as confirmed using the actual size read from storage

#### Scenario: Stored size differs from the declared size
- **WHEN** a client completes an upload whose assembled object is a different size from the size declared when the upload started
- **THEN** the system SHALL reject completion with a client error, SHALL remove the object, and SHALL NOT confirm the media record

#### Scenario: Declared audio is not audio
- **WHEN** a client completes an upload declared as `audio/mpeg` whose stored bytes are not audio
- **THEN** the system SHALL reject completion with a client error, SHALL remove the object, and SHALL NOT confirm the media record

#### Scenario: Audio within limits
- **WHEN** a client completes an upload of a 40-minute MP3 within the size and length limits
- **THEN** the system SHALL confirm the media record with the actual size and the measured duration
