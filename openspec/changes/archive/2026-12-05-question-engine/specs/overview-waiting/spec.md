## MODIFIED Requirements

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
