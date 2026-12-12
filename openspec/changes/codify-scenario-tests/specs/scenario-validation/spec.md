## ADDED Requirements

### Requirement: Reviewers can trace a scenario to executable checks
The validation report SHALL list each scenario in the selected capabilities exactly once under its requirement, identify its tests and distinguish missing or stale links from recorded execution results. A link alone SHALL NOT count as a passing test.

#### Scenario: An existing scenario has no test link
- **WHEN** CI reports on a capability containing an unmapped scenario
- **THEN** the report names the scenario as uncovered, includes it in the total and does not block solely on that historical gap

#### Scenario: A linked test is removed or skipped
- **WHEN** a linked test disappears from collection or does not run
- **THEN** reviewers see the broken link or missing execution and the required check cannot pass on that evidence

#### Scenario: A scenario has multiple checks
- **WHEN** a scenario has a route test and a browser test
- **THEN** reviewers see both tests with their own outcomes and the scenario contributes once to the inventory

### Requirement: Deterministic capture verification is repeatable
Contributors SHALL be able to rerun publication, data ownership and three-page browser checks locally without external credentials or paid calls. Each check SHALL fail on a mismatch and report the affected step without exposing private data.

#### Scenario: A draft becomes readable to a second member
- **WHEN** a contributor runs the publication check
- **THEN** it verifies the same observer's conditional snapshot and denied transcription reads before publication and access to the private story, sources and text after publication

#### Scenario: The member exports and deletes a captured draft
- **WHEN** a contributor runs the data check
- **THEN** it verifies page and chat usage against the member's export and checks that deleting the draft preserves the capture, ordered pages and text without the story link

#### Scenario: Letter verified at both widths
- **WHEN** a contributor runs the three-page journey
- **THEN** each width reports time to an editable draft, text fidelity, source order, layout, per-page toggles and absence from another member's list

### Requirement: New changes identify their regression checks
Each new change SHALL name the runnable checks for its new or changed scenarios and record their results before merge. A manual verification task MUST identify the automated replacement or justify why it needs a human.

#### Scenario: A reviewer sees a manual task
- **WHEN** a proposed task calls for a manual check with neither a named test nor a reason
- **THEN** the author must supply one before the task can be accepted

#### Scenario: A deterministic check fails
- **WHEN** a required regression check fails on a proposed change
- **THEN** the change lacks passing evidence until the check succeeds on the revision under review
