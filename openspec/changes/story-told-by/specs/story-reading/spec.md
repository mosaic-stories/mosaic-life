## MODIFIED Requirements

### Requirement: Default story URL is a reading page
The story's default URL (`/legacy/:legacyId/story/:storyId`) SHALL render the story as typographic reading content: serif body per the app's story typography, with no editor toolbar, no input-style border or box, and no editing affordances inline with the content. The page SHALL show the story's byline, date, visibility badge, a link to the owning legacy, and any inline media. When the story names a teller, the byline SHALL read "Told by {teller} · added by {author}"; otherwise it SHALL name the author. When the viewer is the named teller and not the author, the page SHALL offer a quiet "Remove my name" action.

#### Scenario: Reading a published story
- **WHEN** any user with read access opens a story's default URL
- **THEN** the story renders as formatted text and media with no editor chrome, no bordered content box, and no purple evolution banner

#### Scenario: Mobile reading
- **WHEN** the reading page is viewed at 390px width
- **THEN** the page has no horizontal scroll and all metadata remains visible

#### Scenario: Reading a story with a teller
- **WHEN** a reader opens a story told by Rose Walsh and added by Joe Hewitt
- **THEN** the byline reads "Told by Rose Walsh · added by Joe Hewitt"

#### Scenario: Named member reads the story
- **WHEN** the member named as teller opens the story
- **THEN** a "Remove my name" action is shown, and no edit action is
