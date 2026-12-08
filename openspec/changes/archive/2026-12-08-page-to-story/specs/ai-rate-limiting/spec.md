## MODIFIED Requirements

### Requirement: Per-user request-frequency limiting on LLM-invoking endpoints
The system SHALL limit how often an authenticated user may call an endpoint that invokes an LLM, scoped per user (not per IP, not global), across the following endpoints: sending a chat message, seeding a conversation's opening message, requesting a story rewrite, triggering story context extraction, generating or revising a story-evolution draft, and creating a capture (which queues model work). Limits are evaluated independently per endpoint group (e.g. a user hitting the story-rewrite limit is not blocked from sending chat messages).

#### Scenario: User stays under the frequency limit
- **WHEN** an authenticated user calls an LLM-invoking endpoint fewer times than the configured threshold within the configured time window
- **THEN** the request proceeds normally with no rate-limit rejection

#### Scenario: User exceeds the frequency limit
- **WHEN** an authenticated user calls an LLM-invoking endpoint more times than the configured threshold within the configured time window
- **THEN** the system rejects the request with `429 Too Many Requests` and does not invoke the LLM

#### Scenario: Frequency limit is scoped per user
- **WHEN** two different authenticated users each call the same LLM-invoking endpoint below their own individual thresholds
- **THEN** neither user's requests are rejected because of the other user's activity

#### Scenario: Capture limit
- **WHEN** a member creates more captures than the capture threshold allows within its window
- **THEN** the request is rejected with `429 Too Many Requests` and `Retry-After`, and no capture, upload or job is created by it
