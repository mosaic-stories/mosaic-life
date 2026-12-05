## ADDED Requirements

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
