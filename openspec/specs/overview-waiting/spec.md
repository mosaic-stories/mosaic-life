# overview-waiting Specification

## Purpose

What the Overview page tells a signed-in member is waiting for them across their legacies, starting with details gathered from stories that no one has reviewed yet: which legacies and details it names, where each entry leads, and how it stays quiet when there is nothing to do.

## Requirements

### Requirement: Overview shows where gathered details are waiting
The Overview page SHALL show a card that lists each legacy in which the member is allowed to review and at least one gathered detail has not been reviewed by anyone. Each entry SHALL name the legacy and up to three of those details, most recently gathered first.

#### Scenario: One legacy with waiting details
- **WHEN** an `advocate` of a legacy that has three suggested details opens Overview
- **THEN** the card lists that legacy and names those three details

#### Scenario: More details than are named
- **WHEN** a legacy has seven suggested details the member can review
- **THEN** its entry names the three gathered most recently and says there are others

#### Scenario: Legacy where the member cannot review
- **WHEN** a member is an `admirer` of a legacy that has suggested details
- **THEN** the card does not list that legacy

#### Scenario: Legacy with nothing waiting
- **WHEN** every detail in a legacy has been marked by some member
- **THEN** the card does not list that legacy

### Requirement: The card agrees with the legacy page
The card SHALL name a detail only if the member could mark it in that legacy's People & Places section at that moment, and SHALL list a legacy only if that section holds at least one such detail. It SHALL NOT name, count or hint at a detail the member cannot see.

#### Scenario: Detail from another member's personal story
- **WHEN** the only suggested detail in a legacy comes from another member's `personal` story
- **THEN** the card does not list that legacy for the member

#### Scenario: Detail reviewed by someone else
- **WHEN** another member marks the last suggested detail of a legacy and the member next opens Overview
- **THEN** that legacy is no longer listed

#### Scenario: Same details on both pages
- **WHEN** the member follows an entry to the legacy page
- **THEN** every detail the entry named is listed there as suggested, with review controls

### Requirement: Each entry opens the legacy's People & Places section
Selecting an entry SHALL open that legacy's page with the People & Places section selected. The details the entry named SHALL be reachable there in at most one further step.

#### Scenario: Following an entry
- **WHEN** a member selects the entry for a legacy that also has confirmed details
- **THEN** that legacy's page opens on People & Places, and the line at the top of the section leads to the details no one has reviewed yet

#### Scenario: Following an entry when nothing is confirmed yet
- **WHEN** a member selects the entry for a legacy that has no confirmed details
- **THEN** that legacy's page opens on People & Places with the details no one has reviewed yet at the top

### Requirement: Nothing waiting means no card
When no legacy has details waiting for the member, Overview SHALL NOT show the card, a placeholder for it, or any message that the member is finished or caught up. While the card's information is loading or cannot be loaded, Overview SHALL show neither the card nor an error, and the rest of the page SHALL be unaffected.

#### Scenario: Nothing waiting
- **WHEN** a member opens Overview and no legacy has details waiting for them
- **THEN** no card appears and nothing on the page says they are finished

#### Scenario: Member with no legacies
- **WHEN** a member who belongs to no legacy opens Overview
- **THEN** no card appears and the rest of Overview is as it is today

#### Scenario: Information cannot be loaded
- **WHEN** the card's information cannot be loaded for any legacy
- **THEN** no card and no error message appear, and the other Overview sections work as usual

### Requirement: Calm presentation
The card SHALL NOT show a number of details, a score, streak, timer, completion percentage or reward, and SHALL NOT add a badge or marker to any navigation item. Its copy SHALL use everyday words and SHALL NOT use `claim`, `dispute` or `entity`.

#### Scenario: Several details waiting
- **WHEN** a legacy has several details waiting
- **THEN** the entry names a few of them and says there are others, without stating how many

#### Scenario: Navigation is unmarked
- **WHEN** details are waiting for the member
- **THEN** no item in the header, the sidebar or the mobile bottom bar carries a badge or count

### Requirement: A member can put an entry away
Each entry SHALL offer a control to put it away. An entry put away SHALL stay hidden on that device until newer details are gathered for that legacy. Putting an entry away SHALL NOT change the details or their review status.

#### Scenario: Putting an entry away
- **WHEN** a member chooses "Not now" on a legacy's entry and later reopens Overview on the same device
- **THEN** that entry is not shown

#### Scenario: Newer details arrive
- **WHEN** a story saved afterwards produces a new suggested detail for that legacy and the member opens Overview
- **THEN** the entry is shown again

#### Scenario: Only entry put away
- **WHEN** a member puts away the only entry on the card
- **THEN** the card is no longer shown

#### Scenario: Details are untouched
- **WHEN** a member puts an entry away and then opens that legacy's People & Places section
- **THEN** the same details are listed as suggested, unchanged

### Requirement: The card stays short with many legacies
The card SHALL list at most three legacies at first, those with the most recently gathered waiting details first, and SHALL offer a way to show the others. It SHALL consider at most 24 of the legacies in which the member can review, most recently created first. Gathering the card's information SHALL NOT delay the rest of Overview.

#### Scenario: More than three legacies have something waiting
- **WHEN** five of a member's legacies have details waiting
- **THEN** the card lists three of them and offers to show more

#### Scenario: Showing the others
- **WHEN** the member chooses to show more
- **THEN** the remaining legacies with details waiting are listed in the card

#### Scenario: Rest of the page does not wait
- **WHEN** a member opens Overview
- **THEN** the greeting, question card, legacies and recent stories appear without waiting for the card

#### Scenario: Member of very many legacies
- **WHEN** a member can review in more than 24 legacies
- **THEN** the card considers the 24 created most recently and Overview loads as usual

### Requirement: The card stays current without a live connection
The card SHALL reflect the member's own review actions when they return to Overview, and changes made elsewhere when the member returns to Overview or to the browser tab after a minute or more. Showing the card SHALL NOT hold a live-update connection open.

#### Scenario: Returning after reviewing
- **WHEN** a member follows an entry, marks every waiting detail of that legacy and returns to Overview
- **THEN** that legacy is no longer listed, without a page reload

#### Scenario: Details gathered while the tab was in the background
- **WHEN** a story naming a new person is saved while Overview is open in a background tab and the member returns to the tab a few minutes later
- **THEN** the card lists that legacy without a page reload

#### Scenario: Live updates elsewhere are unaffected
- **WHEN** a member who can review in six legacies has Overview open in one tab and a legacy's People & Places section open in another
- **THEN** the People & Places section still receives live updates
