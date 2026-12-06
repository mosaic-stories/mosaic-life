## MODIFIED Requirements

### Requirement: Uploaded media size is verified against the declared and allowed size
The system SHALL verify, at upload-confirmation time, that the actual size of the stored object matches the size the client declared at presign time and does not exceed the configured maximum upload size, independent of the client-supplied `size_bytes` value used during presign validation. This SHALL hold for the `/api/media` confirmation and for the World API confirmation alike.

#### Scenario: Confirming an upload whose stored object exceeds the maximum allowed size
- **WHEN** a client calls the upload-confirmation endpoint for a media item whose stored object size exceeds the configured maximum upload size
- **THEN** the system SHALL reject the confirmation with a client error, SHALL remove the oversized object from storage, and SHALL NOT mark the media record as confirmed

#### Scenario: Confirming an upload whose stored size differs from the declared size
- **WHEN** a client calls the upload-confirmation endpoint for a media item whose stored object is within the maximum but whose size differs from the size declared at presign time
- **THEN** the system SHALL reject the confirmation with a client error, SHALL remove the object from storage, and SHALL NOT mark the media record as confirmed

#### Scenario: Confirming an upload whose stored object is within limits
- **WHEN** a client calls the upload-confirmation endpoint for a media item whose stored object exists, matches the declared size and is within the configured maximum upload size
- **THEN** the system SHALL mark the media record as confirmed using the actual size read from storage

## ADDED Requirements

### Requirement: Unconfirmed uploads are not usable
A media record whose upload was never confirmed SHALL NOT appear in any media list, gallery, snapshot or attachment list, and SHALL NOT be attachable to a story. Its owner MAY confirm it later. Media confirmed before this requirement existed SHALL count as confirmed.

#### Scenario: Upload abandoned before confirmation
- **WHEN** a member requests an upload for a legacy's gallery and never confirms it
- **THEN** the media item does not appear in that legacy's gallery or in the member's own media list

#### Scenario: Existing media after the change
- **WHEN** a photo uploaded and shown in a gallery before this change is listed after it
- **THEN** it still appears in the gallery
