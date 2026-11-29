## ADDED Requirements

### Requirement: Claude 5.5 task defaults
The application SHALL default Sonnet-family tasks to Sonnet 5.5 and Haiku-family tasks to Haiku 5.5. Entity extraction SHALL default to Sonnet 5.5. Direct Bedrock and LiteLLM catalogs SHALL resolve the new aliases to the same US inference profiles. Existing environment overrides SHALL remain supported.

#### Scenario: Main generation and extraction
- **WHEN** chat, writing, context extraction, memory summarization, or story entity extraction runs without a model override
- **THEN** it uses `claude-sonnet-5-5`, resolving to `us.anthropic.claude-sonnet-5-5` in direct Bedrock mode

#### Scenario: Lightweight supporting tasks
- **WHEN** intent analysis or version change summarization runs without a model override
- **THEN** it uses `claude-haiku-5-5`, resolving to `us.anthropic.claude-haiku-5-5` in direct Bedrock mode

#### Scenario: Preference choices
- **WHEN** a user views AI model preferences
- **THEN** Sonnet and Haiku choices identify version 5.5 and new preferences default to Sonnet 5.5
