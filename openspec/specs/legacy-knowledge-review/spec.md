# legacy-knowledge-review

## Purpose

The section of the web app's legacy page where members see the people, places, events and keepsakes gathered from a legacy's stories, see where each detail came from, and mark it as right or not right.

## Requirements

### Requirement: Legacy page shows gathered details
The legacy page SHALL offer members a section listing the details gathered about the legacy, grouped as people, places, events and keepsakes. Each detail SHALL show its name, its relationship to the legacy's subject when one is known, and links to the stories it came from.

#### Scenario: Member opens the section
- **WHEN** a member opens the section on a legacy that has gathered details
- **THEN** the details appear grouped by kind, each with its name and its source stories

#### Scenario: Following a detail to its story
- **WHEN** a member selects a source story on a detail
- **THEN** that story opens at its reading page

#### Scenario: Nothing gathered yet
- **WHEN** a member opens the section on a legacy with no details the member can see
- **THEN** a warm empty state explains that details appear as stories are shared, and offers a way to write one

#### Scenario: Visitor who is not a member
- **WHEN** someone who is not a member views the legacy page
- **THEN** the section is not offered

### Requirement: Provenance is always shown
Each detail SHALL show whether it was suggested from stories or confirmed by a member, and SHALL name its source stories. The section SHALL NOT present a suggested detail as established fact.

#### Scenario: Suggested detail
- **WHEN** a detail has not been reviewed
- **THEN** it is labelled as suggested from the stories it came from

#### Scenario: Confirmed detail
- **WHEN** a member has confirmed a detail
- **THEN** it is labelled as confirmed and shows who confirmed it

### Requirement: One-step review
A member allowed to review SHALL be able to mark a detail as right or not right with a single action, see the result immediately, and undo it. The controls SHALL be operable by keyboard and labelled for assistive technology.

#### Scenario: Marking a detail as right
- **WHEN** a reviewer marks a suggested detail as right
- **THEN** the detail shows as confirmed without a page reload

#### Scenario: Undoing a mark
- **WHEN** a reviewer undoes a mark they just made
- **THEN** the detail returns to its previous state

#### Scenario: Review request fails
- **WHEN** the request to store a mark fails
- **THEN** the detail returns to its previous state and an unobtrusive message offers a retry

#### Scenario: Keyboard review
- **WHEN** a reviewer moves through the list with the keyboard
- **THEN** each review control can be focused and activated, and announces the detail it applies to

### Requirement: Details marked not right stay recoverable
A detail marked not right SHALL leave the main list and remain available to reviewers in a collapsed group, from which the mark can be withdrawn.

#### Scenario: Marking a detail as not right
- **WHEN** a reviewer marks a detail as not right
- **THEN** it moves out of the main list into the collapsed group

#### Scenario: Withdrawing a not-right mark
- **WHEN** a reviewer withdraws the mark from a detail in the collapsed group
- **THEN** the detail returns to the main list

### Requirement: Read-only view for members who cannot review
Members who are not allowed to review SHALL see confirmed details without review controls.

#### Scenario: Admirer opens the section
- **WHEN** an `admirer` opens the section
- **THEN** they see confirmed details with their source stories and no review controls

### Requirement: Calm presentation
The section SHALL NOT show scores, streaks, timers, completion percentages or rewards. Its copy SHALL use everyday words and SHALL NOT use `claim`, `dispute` or `entity`.

#### Scenario: Suggestions awaiting review
- **WHEN** a legacy has suggested details that no one has reviewed
- **THEN** the section lists them without a progress meter, a score, or a count presented as a goal
