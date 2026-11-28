## MODIFIED Requirements

### Requirement: Evolve capabilities remain intact
With lazy session creation in place, all existing Evolve capabilities — persona chat, context extraction, rewrite with diff review, version history, media, and finish with visibility selection — SHALL continue to function end-to-end through the active Evolve workspace. The superseded phased elicitation-to-review workflow SHALL NOT be exposed or imported by the application.

#### Scenario: Full evolve flow after lazy creation
- **WHEN** a user enters Evolve, chats, extracts context, runs a rewrite, reviews the diff, and finishes with a visibility choice
- **THEN** each step completes as it does today, with the session created at the first AI action rather than on mount

#### Scenario: A persona's opening message survives lazy creation
- **WHEN** a user sends their first message to a persona whose conversation was just lazily created
- **THEN** any server-generated opening message for that conversation is present alongside the user's message, not silently dropped

#### Scenario: Legacy phased workspace is absent
- **WHEN** the application is built or its routes and API are enumerated
- **THEN** the active route uses only the lazy-session Evolve workspace and no legacy phased workspace route, panel, or phase/summarize/generate/revise API is exposed
