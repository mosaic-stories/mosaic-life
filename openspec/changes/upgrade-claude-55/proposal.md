## Why

The owner explicitly approved upgrading Haiku and Sonnet selections to 5.5 and promoting entity extraction to Sonnet in the 2026-11-28 conversation. Early development prioritizes capability over cost optimization.

## What Changes

- Use Sonnet 5.5 for chat, writing, context extraction, memory, and entity extraction.
- Use Haiku 5.5 for intent analysis and version change summaries.
- Align direct Bedrock, local LiteLLM, Helm defaults, settings UI, and model documentation.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `ai-model-catalog`: default Claude family versions and task routing.

## Impact

Configuration, preference defaults/UI, model-resolution tests, and documentation. No new dependency or data migration.

## Non-goals

Changing Opus or embeddings, enabling production knowledge features, wiring stored user model preferences into chat, or rewriting historical documentation.

## Open Questions

None. Model versions and entity-extraction routing were selected by the owner, including authorization to commit and push on develop.
