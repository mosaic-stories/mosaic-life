## ADDED Requirements

### Requirement: Reviewers can inspect one run offline
A reviewer SHALL be able to open an HTML report without a server, scripts or network access and see the capability, tested revision, scenario verdict, counts, distinct linked checks and their outcomes. The page SHALL present only safe evidence from that run.

#### Scenario: A shared check supports multiple scenarios
- **WHEN** a reviewer expands two scenarios backed by the same timed browser test
- **THEN** both identify the test and outcome while its duration and total test count are counted once

#### Scenario: Some evidence is absent
- **WHEN** a reviewer opens a report containing failed, skipped, unresolved, missing or stale links and historical gaps
- **THEN** they can distinguish blocking issues from historical gaps and see which observations are unavailable

#### Scenario: Review from a phone or keyboard
- **WHEN** a reviewer opens the file at 390 px or desktop width and expands a scenario by keyboard
- **THEN** long test names remain readable without horizontal page scrolling and markup-like text is inert

### Requirement: Local and CI reports agree
Every full pilot run that produces scenario JSON SHALL also deliver matching HTML locally and in the downloadable CI artifact. Reporting SHALL preserve the pilot's failure status.

#### Scenario: A run ends in a test failure
- **WHEN** a required check fails and the runner produces evidence
- **THEN** both reports identify the same revision and failure, the command exits unsuccessfully and a previous pass cannot be shown as current
