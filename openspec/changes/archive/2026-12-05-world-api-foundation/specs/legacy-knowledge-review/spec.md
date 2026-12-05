## ADDED Requirements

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
