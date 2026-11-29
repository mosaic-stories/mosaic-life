## Context

The owner selected the 5.5 family upgrade and Sonnet entity extraction, and authorized implementation, commit, and push on develop.

## Goals / Non-Goals

Use the selected versions consistently. Keep Opus, embeddings, production feature flags, and preference-routing behavior unchanged.

## Decisions

Option A (selected by owner): replace Haiku/Sonnet catalog entries and defaults with explicit 5.5 aliases, and promote entity extraction to Sonnet. This keeps aliases truthful and makes configuration inspectable. Defaults remain overridable with the existing environment variables. Existing stored preference values are not migrated because they do not control generation.

Use US inference profiles `us.anthropic.claude-sonnet-5-5` and `us.anthropic.claude-haiku-5-5` across direct Bedrock and LiteLLM. Existing IAM covers their three US destination regions. Keep provider-default inference settings; validate streaming against Bedrock when credentials permit.

## Risks / Trade-offs

- Newer adaptive-thinking defaults can affect latency and output budgets; verify generation, including short summaries, and record results.
- Local provider overrides can mask Bedrock selection; inspect only AI configuration and exercise direct Bedrock separately when available.
- Existing persisted model preferences may still name old versions, but are not used by generation.

## Observability

Existing `ai.bedrock.stream` spans, `ai.model.alias` / `ai.model.id` attributes, `bedrock.model_resolved` logs, and AI duration/token metrics report the new selections. No new telemetry surface is needed.

## Migration Plan

No schema or vector migration. Release through existing develop/staging and main/production workflows. Roll back by reverting this commit and redeploying.

## Open Questions

None.

Request for Approval: Option A. Approved by the owner's explicit instruction in the 2026-11-28 conversation.
