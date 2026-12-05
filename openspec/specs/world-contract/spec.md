# world-contract Specification

## Purpose

The published OpenAPI document for the World API, its stable operation names and experimental marking, the generated TypeScript client, and the rule that the web app reaches the World API only through that client.

## Requirements

### Requirement: The World API has its own published document
The repository SHALL contain an OpenAPI document that describes every operation under `/api/world/v1` and no other route. Every operation in it SHALL have a stable name and SHALL be marked experimental until the contract is declared stable.

#### Scenario: Document contents
- **WHEN** the World API document is generated
- **THEN** it lists the snapshot, event stream, app-state, entity and claim-review operations, each with a name and an experimental marking, and lists no route outside `/api/world/v1`

#### Scenario: Operation names are stable
- **WHEN** a World route's handler function is renamed without changing its declared operation name
- **THEN** the generated document is unchanged

### Requirement: The published document matches the running API
A change to a World route that is not reflected in the committed document SHALL fail the build.

#### Scenario: Route changed without regenerating
- **WHEN** a World route's request or response shape changes and the committed document is not regenerated
- **THEN** the continuous-integration check fails and names the document as stale

### Requirement: A TypeScript client is generated from the document
The repository SHALL contain a TypeScript client whose request and response types are generated from the World API document. Client types that are out of date with the document SHALL fail the build.

#### Scenario: Types follow the document
- **WHEN** a field is added to a World response and the document and client are regenerated
- **THEN** the client's type for that response includes the field

#### Scenario: Stale client
- **WHEN** the document changes and the client types are not regenerated
- **THEN** the continuous-integration check fails

### Requirement: The web app uses the World API only through the client
Code in `apps/web` outside the client SHALL NOT name a World API path. The client SHALL NOT depend on the rest of the web app.

#### Scenario: Direct call added
- **WHEN** a web feature calls a `/api/world` path without going through the client
- **THEN** the frontend validation check fails

#### Scenario: Client imports app code
- **WHEN** the client imports a module from elsewhere in the web app
- **THEN** the frontend validation check fails

### Requirement: World operations share one access decision
Every World API operation SHALL refuse a caller who is not signed in with 401 and a signed-in caller who is not a member of the legacy with 403. A legacy that does not exist SHALL answer the same as one the caller is not a member of.

#### Scenario: Not signed in
- **WHEN** a client without a session calls any World API operation
- **THEN** the response is 401

#### Scenario: Legacy does not exist
- **WHEN** a signed-in user calls a World API operation for a legacy identifier that does not exist
- **THEN** the response is the same 403 a non-member receives

### Requirement: Shipped World operations keep working
The entity listing, entity detail and claim review operations SHALL keep their paths, parameters and response shapes.

#### Scenario: Existing client
- **WHEN** a client written against the first World API endpoints lists entities and confirms a claim
- **THEN** both requests succeed with the same response shapes as before
