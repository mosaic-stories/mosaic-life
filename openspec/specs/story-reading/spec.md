# story-reading

## Purpose

How a story is presented at its default URL: typographic rendering, metadata (byline, date, visibility, legacy link), author actions, and the draft-resume affordance. This is the read-only surface of the story lifecycle — see `story-authoring` for the edit surface and `evolve-workspace` for the AI workspace. (Spec 02 story-responses will later render onto this surface.)

## Requirements

### Requirement: Default story URL is a reading page
The story's default URL (`/legacy/:legacyId/story/:storyId`) SHALL render the story as typographic reading content: serif body per the app's story typography, with no editor toolbar, no input-style border or box, and no editing affordances inline with the content. The page SHALL show the story's byline, date, visibility badge, a link to the owning legacy, any inline media, and the attached photos the reader may see, in a quiet row after the body and before reactions and responses. Choosing an attached photo SHALL show it larger with its caption, without leaving the page. When the story names a teller, the byline SHALL read "Told by {teller} · added by {author}"; otherwise it SHALL name the author. When the viewer is the named teller and not the author, the page SHALL offer a quiet "Remove my name" action.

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

#### Scenario: Reading a story with a teller
- **WHEN** a reader opens a story told by Rose Walsh and added by Joe Hewitt
- **THEN** the byline reads "Told by Rose Walsh · added by Joe Hewitt"

#### Scenario: Named member reads the story
- **WHEN** the member named as teller opens the story
- **THEN** a "Remove my name" action is shown, and no edit action is

### Requirement: Author actions are quiet and secondary
For the story's author, the reading page SHALL offer an `Edit` action and an overflow menu containing at minimum version history, delete, and the entry to the AI workspace. The AI-workspace entry SHALL live in the overflow menu only — no standalone button. Non-authors SHALL see none of these actions.

#### Scenario: Author views own story
- **WHEN** the author opens their story's reading page
- **THEN** an Edit button and an overflow menu are present without dominating the reading layout

#### Scenario: Non-author views a story
- **WHEN** a user who is not the author opens a story they can read
- **THEN** no Edit button, overflow menu, or AI-workspace entry is shown

### Requirement: Draft resume is a quiet inline line
When the viewing user has an unfinished evolution draft for the story, the reading page SHALL indicate it with a single inline text line under the title (e.g. "You have an unfinished draft — continue editing") linking to the draft. It SHALL NOT render a banner, and SHALL NOT offer a destructive discard action on the reading page.

#### Scenario: Author with an in-progress evolution reads the story
- **WHEN** the author opens the reading page of a story that has an unfinished evolution session
- **THEN** one quiet inline line under the title links to resume the draft, and no banner or red Discard button appears
