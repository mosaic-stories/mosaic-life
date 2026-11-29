# AI Models Reference

This document lists all AI models used by the Mosaic Life application, their configuration, and how to swap them.

## Architecture

Production and staging (ECS Fargate) call **Amazon Bedrock directly** from core-api (`AI_LLM_PROVIDER=bedrock`, `AI_EMBEDDING_PROVIDER=bedrock` in `infra/config/runtime-env/{prod,staging}.yaml`). LiteLLM is **not deployed in AWS**. Core-api code uses **alias names** (e.g., `claude-sonnet-5-5`) and the alias catalog `services/core-api/app/config/bedrock_models.yaml` maps them to Bedrock model IDs. Model swaps are a catalog edit, not a code change.

```
core-api (alias names) --> bedrock_models.yaml --> Amazon Bedrock   (prod, staging)
core-api (alias names) --> LiteLLM proxy (optional) --> Bedrock      (local dev, default provider setting)
```

The code default in `settings.py` is still `AI_LLM_PROVIDER=litellm` (proxy at `LITELLM_BASE_URL`, `http://localhost:14000`). The LiteLLM service in `infra/compose/docker-compose.yml` is currently commented out, so for local dev either run a LiteLLM proxy with `infra/compose/litellm-config.yaml` or set both provider variables to `bedrock` and use AWS credentials.

## Models in Use

### Chat / Generation Models

| Alias | Underlying Model | Provider | Use Cases |
|---------------|-----------------|----------|-----------|
| `claude-sonnet-5-5` | `us.anthropic.claude-sonnet-5-5` | Bedrock (cross-region) | AI personas (biographer, friend, colleague, family), story evolution, story rewriting, context extraction, memory summarization, entity extraction |
| `claude-haiku-5-5` | `us.anthropic.claude-haiku-5-5` | Bedrock (cross-region) | Intent analysis, change summaries |

Production currently disables graph augmentation and knowledge extraction; staging enables both. Model upgrades do not change those flags. Explicit local model environment overrides continue to take precedence.

The settings UI offers 5.5 choices, but persisted user model preferences do not currently route generation. Existing saved preferences are not migrated.

### Embedding Models

| Alias | Underlying Model | Provider | Use Cases |
|---------------|-----------------|----------|-----------|
| `titan-embed-text-v2` | `amazon.titan-embed-text-v2:0` | Bedrock | Vector embeddings for RAG retrieval (1024 dimensions) |

### Additional Models (Available but not used by core-api)

These models are in the alias catalog and available for future use:

| Alias | Underlying Model | Provider |
|---------------|-----------------|----------|
| `claude-opus-4-6` | `us.anthropic.claude-opus-4-6-v1` | Bedrock |
| `claude-opus-5` | `us.anthropic.claude-opus-5` (cross-region) / `anthropic.claude-opus-5` (local LiteLLM config) | Bedrock |
| `glm-5` | `zai.glm-5` (identical in all environments — no cross-region inference profile available) | Bedrock |
| `qwen3-next-80b` | `qwen.qwen3-next-80b-a3b` | Bedrock |
| `kimi-k2.5` | `moonshotai.kimi-k2.5` | Bedrock |
| `voxtral-small-24b` | `mistral.voxtral-small-24b-2507` | Bedrock |
| `voxtral-mini-3b` | `mistral.voxtral-mini-3b-2507` | Bedrock |
| `magistral-small` | `mistral.magistral-small-2509` | Bedrock |
| `mistral-large-3` | `mistral.mistral-large-3-675b-instruct` | Bedrock |
| `nova-multimodal-embeddings` | `amazon.nova-2-multimodal-embeddings-v1:0` | Bedrock |
| `llama4-maverick-17b` | `us.meta.llama4-maverick-17b-instruct-v1:0` | Bedrock |

## Configuration Locations

### Where model aliases are referenced in core-api

| Setting | Default | File | Env Var Override |
|---------|---------|------|------------------|
| Persona model IDs (inherited) | `claude-sonnet-5-5` | `services/core-api/app/config/settings.py` | `DEFAULT_CHAT_MODEL_ID` |
| Context extraction | inherits default chat model | `services/core-api/app/config/settings.py` | `CONTEXT_EXTRACTION_MODEL_ID` |
| Conversation memory | inherits default chat model | `services/core-api/app/services/memory.py` | `DEFAULT_CHAT_MODEL_ID` |
| Evolution summarization (reserved; no call sites) | `claude-sonnet-5-5` | `services/core-api/app/config/settings.py` | `EVOLUTION_SUMMARIZATION_MODEL_ID` |
| Change summaries | `claude-haiku-5-5` | `services/core-api/app/config/settings.py` | `CHANGE_SUMMARY_MODEL_ID` |
| Intent analysis | `claude-haiku-5-5` | `services/core-api/app/config/settings.py` | `INTENT_ANALYSIS_MODEL_ID` |
| Entity extraction | `claude-sonnet-5-5` | `services/core-api/app/config/settings.py` | `ENTITY_EXTRACTION_MODEL_ID` |
| Embedding model | `titan-embed-text-v2` | `services/core-api/app/adapters/litellm.py` | N/A (protocol default) |

### Where model mappings are defined

| Environment | File |
|-------------|------|
| Production and staging (direct Bedrock) | `services/core-api/app/config/bedrock_models.yaml` |
| Local dev with a LiteLLM proxy | `infra/compose/litellm-config.yaml` |
| Dormant EKS return path | `infra/helm/litellm/templates/configmap.yaml` |

`bedrock_models.yaml` must keep the same alias set as the Helm LiteLLM configmap; a unit test in `tests/adapters/test_bedrock.py` enforces it. IDs not in the catalog (raw Bedrock IDs, inference-profile ARNs) pass through unchanged.

## How to Swap a Model

### Scenario: Replace Claude Sonnet 5.5 with a different model

1. Add an explicit, versioned alias for the replacement model in the catalog and both LiteLLM configs.
2. Update the appropriate task settings/defaults (or environment overrides) to select that alias; keep versioned aliases truthful.
3. Validate streaming, guardrails, and task output limits. Claude 5.5 uses adaptive thinking by default; this application keeps provider-default inference settings.
4. Merge to `develop` (staging) then `main` (prod); the release workflow deploys core-api.

### Scenario: Add a completely new model

1. Add the alias to `bedrock_models.yaml` and the LiteLLM configs.
2. Reference the new alias in `settings.py` or `personas.yaml` as needed.
3. Make sure the core-api task role allows the model (IAM is in `infra/cdk`).

## Provider Selection

Core-api supports three AI providers, configured via `AI_LLM_PROVIDER` / `AI_EMBEDDING_PROVIDER`:

| Provider | Value | When to Use |
|----------|-------|-------------|
| **Bedrock** | `bedrock` | Production and staging: direct calls using the alias catalog |
| **LiteLLM** | `litellm` | Local dev through a proxy (the code default) |
| **OpenAI** | `openai` | Testing with OpenAI models directly |

## Future Roadmap

- **Bedrock guardrails** - set via `BEDROCK_GUARDRAIL_ID` / `BEDROCK_GUARDRAIL_VERSION` in the runtime env files (enabled in prod).
- **Per-user budgets and routing** - these were LiteLLM features (tag routing, customer groups, virtual keys). They would need either a LiteLLM redeploy or an in-app equivalent.
