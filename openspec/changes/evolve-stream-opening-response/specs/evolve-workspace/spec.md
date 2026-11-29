## ADDED Requirements

### Requirement: Requested openings render incrementally
After the user selects Start chat, Evolve SHALL render each received opening or Discuss-summary chunk progressively before stream completion. Before the first chunk it SHALL show starting feedback. Message sending SHALL remain unavailable until initialization completes. This requirement applies on desktop and mobile and does not change the explicit activation gate.

#### Scenario: First chunk arrives while generation continues
- **WHEN** the server sends an opening chunk and has not sent completion
- **THEN** the chunk is visible in the transcript while message sending remains unavailable

#### Scenario: Subsequent chunks and completion
- **WHEN** more opening chunks arrive followed by successful completion
- **THEN** the visible response grows incrementally and becomes one saved assistant message before message sending becomes available

#### Scenario: Summary generation
- **WHEN** Start chat requests an evolve summary for an existing source conversation
- **THEN** existing history and the progressively arriving summary are rendered without duplicating the existing messages

#### Scenario: Tool remount during generation
- **WHEN** the user switches away from chat and returns while the opening is still generating
- **THEN** the partial opening is retained and subsequent chunks continue updating that same response without another generation request

#### Scenario: Interrupted opening and retry
- **WHEN** opening generation fails after partial text has arrived
- **THEN** partial text remains visibly failed with a retry action and message sending remains unavailable
- **AND** retry reloads saved history, removes the failed transient placeholder, and reuses any persisted opening before generating another

#### Scenario: Discard while a chunk is pending
- **WHEN** the user discards or leaves the workspace during generation
- **THEN** generation is cancelled locally and late chunks cannot restore the discarded transcript

#### Scenario: Returning to saved history
- **WHEN** Start chat reveals an existing conversation that needs no new opening
- **THEN** saved history is shown without a new default generation request or simulated typing animation
