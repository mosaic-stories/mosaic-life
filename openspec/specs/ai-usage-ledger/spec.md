# ai-usage-ledger Specification

## Purpose
The usage ledger records model calls and derivations with their actor, scope, provider/model, and reported units, and travels with member and legacy deletion/export.
## Requirements
### Requirement: Every derivation and model call is recorded
Each model call and each derivation SHALL write one usage record naming the member who triggered it, the legacy when there is one, the operation, the provider and model, the units used (input and output tokens, seconds of audio, images) and whose key paid. Units a provider does not report SHALL be left empty, never estimated.

#### Scenario: A page is read
- **WHEN** a three-page capture is read
- **THEN** three usage records exist for operation `page.read`, each naming the member, the legacy, the model, one image and the tokens the provider reported

#### Scenario: A chat message
- **WHEN** a member sends a message in an AI conversation
- **THEN** one usage record exists for that reply with the member, the legacy, the model and its token counts

#### Scenario: Stream cut short
- **WHEN** a streamed reply is aborted before the provider reports usage
- **THEN** a usage record exists for it with empty token counts

### Requirement: The ledger is written, not enforced
Recording usage SHALL NOT block, delay or fail the work it records. A failure to write a usage record SHALL be logged and SHALL NOT fail the request or job.

#### Scenario: Ledger write fails
- **WHEN** writing a usage record fails
- **THEN** the member's reply or draft is delivered as usual and an error is logged

### Requirement: The member's usage travels with their data
A member's data export SHALL include their usage records. Deleting a member's account SHALL delete their usage records. Deleting a legacy SHALL keep the records of usage on it, without the legacy reference.

#### Scenario: Account deleted
- **WHEN** a member deletes their account
- **THEN** no usage record names them

#### Scenario: Legacy deleted
- **WHEN** a legacy is deleted
- **THEN** usage records that named it remain, with no legacy

