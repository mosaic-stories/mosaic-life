## MODIFIED Requirements

### Requirement: No side effects before the first AI action
Opening the Evolve workspace SHALL NOT create an evolution session, an AI conversation, or any other record. A session and its conversation SHALL be created only on a deliberate action that requires them: Start chat, context extraction, rewrite, or manual draft save. Session creation SHALL NOT generate a chat opening. Empty internal conversations required by non-chat tools SHALL be permitted until Start chat is requested. Conversations SHALL be created only for personas actually used.

If an evolution session already exists for the story and its canonical conversation belongs to the active persona, that conversation SHALL be reused. A new conversation SHALL be created only when the active persona has none.

#### Scenario: Visit and leave without acting
- **WHEN** a user opens Evolve and leaves without taking an action
- **THEN** no session or conversation is created and no chat opening or summary is generated

#### Scenario: Start chat creates exactly one conversation
- **WHEN** a user selects Start chat with no existing session
- **THEN** one evolution session and one conversation for the selected persona are created, followed by the requested opening

#### Scenario: Resuming a session does not duplicate the conversation
- **WHEN** a user returns and selects Start chat for the session's existing persona
- **THEN** its canonical conversation and messages are reused without another default opening

#### Scenario: Other tools do not start chat
- **WHEN** a user saves a draft, extracts context, or requests a rewrite before starting chat
- **THEN** any required session is created without generating a chat opening or activating the chat interface

### Requirement: Evolve capabilities remain intact
All existing Evolve capabilities — persona chat, context extraction, rewrite with diff review, version history, media, and finish with visibility selection — SHALL continue to function with explicit chat activation.

#### Scenario: Full evolve flow
- **WHEN** a user enters Evolve, selects Start chat, chats, extracts context, runs a rewrite, reviews the diff, and finishes with a visibility choice
- **THEN** each step completes successfully

#### Scenario: Opening precedes the first user prompt
- **WHEN** a user selects Start chat for a new conversation
- **THEN** starting feedback appears immediately and the generated opening is displayed before the composer becomes available for the first prompt

## ADDED Requirements

### Requirement: Chat is explicitly activated
On each workspace visit, the transcript and composer SHALL remain unavailable until the user selects Start chat for the active persona. Persona selection and Start chat SHALL be available before activation. Activation SHALL survive tool changes during that visit and reset when leaving or discarding. Merely opening a tool, selecting a persona, restoring a session, or following a Discuss link SHALL NOT generate chat content.

#### Scenario: Fresh desktop or mobile chat
- **WHEN** a user opens the chat tool without having selected Start chat
- **THEN** persona selection and Start chat are shown, and transcript and composer are hidden

#### Scenario: History restoration
- **WHEN** a user returns to a workspace with existing conversation messages
- **THEN** Start chat reveals those messages after loading without generating another default opening

#### Scenario: Start is in progress
- **WHEN** session preparation, history loading, or opening generation is pending
- **THEN** visible starting feedback is shown and repeated starts, persona changes, and message sending are unavailable

#### Scenario: Start fails and is retried
- **WHEN** initialization fails and the user retries
- **THEN** an actionable error is shown, the existing conversation is reused, and any already persisted opening is loaded before another generation is attempted

#### Scenario: Tool remount and persona switch
- **WHEN** a user switches tools or returns to an already activated persona within the same workspace visit
- **THEN** its activation is preserved and no duplicate opening is generated

#### Scenario: Discuss entry with summary mode
- **WHEN** Evolve is entered with a source conversation requiring a summary
- **THEN** summary generation waits for Start chat and does not repeat on tool remount during the activation flow

#### Scenario: Discard and reopen
- **WHEN** a user discards a session and reopens Evolve
- **THEN** Start chat is shown again and no chat generation occurs until selected
