## MODIFIED Requirements

### Requirement: Default story URL is a reading page
The story's default URL (`/legacy/:legacyId/story/:storyId`) SHALL render the story as typographic reading content: serif body per the app's story typography, with no editor toolbar, no input-style border or box, and no editing affordances inline with the content. The page SHALL show the story's byline (author), date, visibility badge, a link to the owning legacy, any inline media, and the attached photos the reader may see, in a quiet row after the body and before reactions and responses. Choosing an attached photo SHALL show it larger with its caption, without leaving the page.

#### Scenario: Reading a published story
- **WHEN** any user with read access opens a story's default URL
- **THEN** the story renders as formatted text and media with no editor chrome, no bordered content box, and no purple evolution banner

#### Scenario: Mobile reading
- **WHEN** the reading page is viewed at 390px width
- **THEN** the page has no horizontal scroll and all metadata remains visible

#### Scenario: Story with attached photos
- **WHEN** a reader opens a story with two attached photos they may see
- **THEN** both photos show after the body, and choosing one shows it larger with its caption

#### Scenario: Story with no attachments
- **WHEN** a reader opens a story with no attachments they may see
- **THEN** no empty photo area is shown
