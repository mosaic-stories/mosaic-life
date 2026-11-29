## Why

The first Evolve chat send currently waits for session creation and a server-generated opening before the user can see the conversation. The user's November 29, 2026 request replaces that implicit first-send behavior with an explicit Start chat action, so opening generation happens only when requested.

## What Changes

- Show persona selection and a Start chat button before chat is started; hide the transcript and composer until requested.
- Start chat prepares the conversation and generates its opening with immediate progress feedback; enable sending only after initialization settles.
- Prevent opening generation from page/tool mounts, persona selection, manual saves, context extraction, and rewrite session creation.
- Preserve existing conversation history and reuse it without regenerating an opening.
- Cover desktop, mobile, switching tools/personas, failures, retries, and discard/reopen.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `evolve-workspace`: Explicit chat activation and user-requested opening generation, independent of evolution-session creation.

## Non-goals

Changing persona prompts (including the separate Karen identity problem), rewriting chat outside Evolve, changing authentication, schemas, dependencies, deployment, or rewrite/context behavior beyond removing incidental chat openings.

## Open Questions

None. Option A approved by the user on November 29, 2026: require Start chat on every visit, including restored history and Discuss entries.

## Impact

Frontend: AIChatTool, workspace activation state, useConversationSeed, useEnsureEvolveSession, desktop/mobile panel lifecycle, and their tests. Backend: remove unconditional opening generation from the evolution-start route, using the existing conversation seed endpoint for requested openings. No schema migration, new endpoint, or dependency. Existing staged/unstaged chat changes are inputs to preserve and adapt during implementation; unrelated story-save tasks remain untouched.
