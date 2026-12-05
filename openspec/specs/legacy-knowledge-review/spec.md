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

### Requirement: Confirmed details come before details no one has reviewed
For a member allowed to review, the section SHALL list confirmed details first, followed by the details no one has reviewed yet, each part under its own heading and grouped by kind. A part with no details SHALL NOT be shown. Each part SHALL page on its own, so the second part is on the page however many confirmed details there are.

#### Scenario: Both parts present
- **WHEN** a reviewer opens the section on a legacy that has confirmed details and suggested details
- **THEN** the confirmed details appear first under "Confirmed" and the suggested details after them under "Suggested from stories", each part grouped by kind

#### Scenario: Many confirmed details
- **WHEN** a legacy has 200 confirmed details and three suggested details
- **THEN** the three suggested details are on the page without the reviewer asking for more confirmed details

#### Scenario: Nothing confirmed yet
- **WHEN** a legacy has suggested details and no confirmed details
- **THEN** only the suggested part is shown, with no empty heading above it

#### Scenario: Marking a detail as right
- **WHEN** a reviewer marks a suggested detail as right
- **THEN** the detail moves to the confirmed part and the message that confirms the mark still offers undo

#### Scenario: Admirer sees one part
- **WHEN** an `admirer` opens the section
- **THEN** they see the confirmed details only, as before

### Requirement: Reviewers can reach the unreviewed details in one step
When both parts are present for a member allowed to review, the top of the section SHALL carry one line saying that some details further down have not been looked at yet, with a link that moves to the second part. The line SHALL NOT state how many there are. It SHALL NOT be shown when there is nothing left to review, when the second part is already first, or to a member who cannot review.

#### Scenario: Following the line
- **WHEN** a reviewer selects the link in the line
- **THEN** the page moves to the heading of the second part and keyboard focus goes with it

#### Scenario: No number
- **WHEN** several details have not been reviewed
- **THEN** the line says that some have not been looked at yet, without stating how many

#### Scenario: Everything is confirmed
- **WHEN** a reviewer opens the section and every detail is confirmed
- **THEN** the line is not shown

#### Scenario: Suggested details already first
- **WHEN** a reviewer opens the section and no detail is confirmed
- **THEN** the line is not shown, because the suggested details are already at the top

#### Scenario: No line for an admirer
- **WHEN** an `admirer` opens the section
- **THEN** the line is not shown

### Requirement: The section stays current
While the section is open, details gathered or reviewed elsewhere SHALL appear without the member reloading the page. A change arriving from elsewhere SHALL NOT undo a review action the member is in the middle of. When live updates are unavailable the section SHALL still load, and SHALL refresh when the member returns to the tab.

#### Scenario: Details gathered from a new story
- **WHEN** a member has the section open and a story naming a new person is saved in another tab
- **THEN** the person appears in the section, labelled as suggested, without a reload

#### Scenario: Another member reviews a detail
- **WHEN** a member has the section open and another member marks a suggested detail as right
- **THEN** the detail shows as confirmed, with that member's name, without a reload

#### Scenario: Update arrives during the member's own review
- **WHEN** an update arrives from elsewhere while the member's own mark on a detail is still being saved
- **THEN** the member's mark stays shown and is not replaced by the older state

#### Scenario: Live updates unavailable
- **WHEN** live updates are turned off or the connection is refused
- **THEN** the section loads as usual, shows no error about live updates, and refreshes when the member returns to the tab

### Requirement: Newly gathered details are marked quietly
Details gathered since the member last opened the section SHALL carry a "New" label for that visit. The label SHALL follow the member across devices. The section SHALL NOT show a count of new details, and SHALL NOT mark the section's tab.

#### Scenario: Returning after new details were gathered
- **WHEN** a member opens the section after a story saved since their last visit produced a new detail
- **THEN** that detail shows a "New" label and details they had already seen do not

#### Scenario: Opening the section again
- **WHEN** the member leaves the section and opens it again with nothing gathered in between
- **THEN** no detail shows a "New" label

#### Scenario: First visit
- **WHEN** a member opens the section for the first time
- **THEN** no detail shows a "New" label

#### Scenario: No count
- **WHEN** several details are new to the member
- **THEN** each shows its own label and nothing on the page states how many there are
