# background-jobs Specification

## Purpose
Durable database-backed jobs provide transactional enqueueing, leasing, retries, provider waiting, priorities, periodic work, retention, and observability across core-api tasks.
## Requirements
### Requirement: Background work is recorded with the change that asks for it
Work that runs after a request returns, and that a member is waiting on, SHALL be recorded in the database in the same transaction as the change that asks for it. If that change fails and is rolled back, no work SHALL remain queued for it.

#### Scenario: Capture created
- **WHEN** a member creates a capture
- **THEN** the capture and its queued reading job exist together after the request returns

#### Scenario: Request fails after enqueue
- **WHEN** a request enqueues a job and then fails before committing
- **THEN** no job for it exists and no work runs

### Requirement: Queued work survives a deploy or a killed task
Queued work SHALL NOT be lost when core-api is restarted, replaced by a deploy, or stopped without warning. Work that was running in a stopped task SHALL become claimable again within its lease and SHALL then run to completion.

#### Scenario: Deploy while work is queued
- **WHEN** jobs are queued and core-api is replaced by a new deploy before they start
- **THEN** the new task runs them and their captures reach a draft

#### Scenario: Task killed mid-job
- **WHEN** the task running a job is stopped without a graceful shutdown
- **THEN** another worker claims the job after its lease lapses and the job completes, without producing a second derived text or a second draft

### Requirement: Each job runs once at a time
At most one worker SHALL run a given job at any moment, including while two core-api tasks run side by side during a deploy. A job's effects SHALL be safe to repeat, so a job retried after a lost lease leaves the same result as one that ran once.

#### Scenario: Two tasks during a rolling deploy
- **WHEN** two core-api tasks are both running workers and one job is queued
- **THEN** exactly one of them runs it

#### Scenario: Retried after the effect was written
- **WHEN** a reading job wrote a page's derived text and then lost its lease before finishing
- **THEN** the retried job reuses that text and the page has one derived text of that kind

### Requirement: Failed work is retried with backoff, then stops
A job that fails with a temporary error SHALL be retried after an increasing delay, up to a limit set per job kind. A job that fails with a permanent error, or that reaches its limit, SHALL stop as failed and SHALL report a reason its member can be told in plain words.

#### Scenario: Provider throttles
- **WHEN** a reading job's model call is throttled
- **THEN** the job is retried later, and the member's capture still shows it is being read

#### Scenario: Retries exhausted
- **WHEN** a reading job has failed its last allowed attempt
- **THEN** the job is failed, its capture shows it could not be read, and the member can write it themselves

### Requirement: Work waits when its provider is unavailable
A job whose kind declares that it needs an AI provider SHALL wait without consuming attempts when that provider is not configured or not able to do the work, and SHALL resume on its own once the provider becomes available. A job whose kind declares no provider need SHALL never wait for a provider or an allowance.

#### Scenario: Reading turned off
- **WHEN** page reading is turned off and a member creates a capture
- **THEN** the capture's pages are stored, the capture shows it is waiting, and no model call is made

#### Scenario: Reading turned back on
- **WHEN** page reading is turned on again while captures are waiting
- **THEN** their jobs run without any member action

#### Scenario: Work that calls no model
- **WHEN** no AI provider is configured and a job of a kind that calls no model is queued
- **THEN** it runs as usual and never shows as waiting

### Requirement: Members' captures are not held behind bulk work
Each job kind SHALL have a priority, and queued work SHALL be started in priority order, then in the order it became due. Bulk work SHALL be given a lower priority than work a member is waiting on, and each kind MAY be limited in how many of its jobs run at once across all core-api tasks, so bulk work never takes every worker.

#### Scenario: Page capture during a bulk photo upload
- **WHEN** fifty low-priority photo jobs are queued and a member then creates a page capture
- **THEN** the page capture's reading starts as soon as a worker is free, before the remaining photo jobs

#### Scenario: Concurrency limit across tasks
- **WHEN** a kind is limited to two at a time and two core-api tasks each have free workers during a deploy
- **THEN** no more than two jobs of that kind run at once across both tasks

### Requirement: Work can ask to run again later
A running job SHALL be able to release itself to run again after a delay it names, without consuming an attempt, up to a limit set per kind. Past that limit it SHALL fail as any job does.

#### Scenario: Polling an outside service
- **WHEN** a job finds an outside service has not finished and asks to run again in 30 seconds, ten times in a row
- **THEN** it runs again each time with its attempts unchanged, and completes when the service finishes

### Requirement: Periodic work runs once per period
Work registered to run periodically SHALL run once per period across all core-api tasks, and SHALL never run twice at once, including while two tasks run side by side during a deploy.

#### Scenario: Daily sweep with two tasks
- **WHEN** a daily periodic job is due and two core-api tasks are running
- **THEN** exactly one run of it happens that day

### Requirement: Finished work is cleared after a retention period
Succeeded jobs SHALL be removed after 30 days and failed jobs after 90 days. Removing a job SHALL NOT remove the capture, derived text, draft or usage record it produced.

#### Scenario: Old job removed
- **WHEN** a job succeeded more than 30 days ago
- **THEN** it no longer exists and the capture it served still shows its draft

### Requirement: Background work is observable
Each claim, run, retry, wait and failure SHALL emit a trace span, a metric and a structured log event naming the job kind and outcome. No log or span SHALL contain page content or derived text.

#### Scenario: Investigating a failed reading
- **WHEN** an operator looks up a failed reading job by its identifier
- **THEN** the logs show each attempt, its outcome and the error kind, and contain none of the page's text

