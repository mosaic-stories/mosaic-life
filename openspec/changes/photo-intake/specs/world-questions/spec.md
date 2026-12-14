## MODIFIED Requirements

### Requirement: A contributor can read a legacy's open questions
The World API SHALL offer a read for one legacy that returns open questions for the caller. Each question SHALL carry a stable identifier, its text, its lens (or none), whether it is a gap question or a starter, the ways it can be answered, and for a gap question the rule, the entity or photo it concerns when there is one, and a written reason. The ways to answer SHALL be `story`, `conversation` and `recording`, except that a photo question SHALL be answerable by `story` and `recording` only. The read SHALL return at most `limit` questions (default 3, maximum 20) and SHALL say whether more exist without stating how many.

#### Scenario: Contributor asks
- **WHEN** an `advocate` reads the questions for a legacy that has no home described
- **THEN** the response includes a gap question with rule `no_home`, no entity, a reason, and answer types `story`, `conversation` and `recording`

#### Scenario: More questions than the limit
- **WHEN** a legacy has six open questions for the caller and the caller asks with the default limit
- **THEN** three questions are returned, `has_more` is true, and no count appears anywhere in the response

#### Scenario: Photo question
- **WHEN** an `advocate` reads the questions for a legacy whose gallery holds a photo that no readable story carries
- **THEN** the response includes a gap question with rule `photo_untold`, that photo's identifier, no entity, a reason, and answer types `story` and `recording`

### Requirement: House lens finds gaps in the home
Under the house lens the engine SHALL apply five rules: `no_home` when no visible place is a residence; `home_thin` for each visible residence evidenced by exactly one readable story; `object_untold` for each visible object evidenced by one readable story and having no description; `photo_untold` for each prepared photo in the legacy's gallery that the caller can see and that is attached to no story the caller can read; `no_objects` when no object is visible. A gap question SHALL stop being returned once its gap is filled in the caller's view.

#### Scenario: A home is described
- **WHEN** a story naming the subject's residence is gathered and becomes visible to the caller
- **THEN** the caller no longer receives `no_home`, and receives `home_thin` for that residence

#### Scenario: A second story about the home
- **WHEN** a second readable story is gathered that evidences the same residence
- **THEN** the `home_thin` question for that residence is no longer returned

#### Scenario: No objects yet
- **WHEN** no object is visible to the caller
- **THEN** the caller receives the `no_objects` question

#### Scenario: A photo gets its story
- **WHEN** a contributor receives `photo_untold` for a gallery photo, and a story the contributor can read is published with that photo attached, by any author
- **THEN** the `photo_untold` question for that photo is no longer returned to them

### Requirement: Gap questions come before starters in a fixed order
Gap questions SHALL be ordered by rule (`no_home`, `home_thin`, `object_untold`, `photo_untold`, `no_objects`), then by the most recently gathered entity or most recently added photo first, then by name. Starters SHALL follow all gap questions.

#### Scenario: Two untold objects
- **WHEN** two untold objects are visible and one was gathered yesterday and the other last week
- **THEN** the question about yesterday's object comes first

#### Scenario: Photos after objects
- **WHEN** a caller has an `object_untold` question and two `photo_untold` questions, one for a photo added today and one for a photo added last month
- **THEN** the object question comes first, then today's photo, then last month's photo

### Requirement: Responses only for the caller's current questions
A response SHALL be accepted only for a question currently open for the caller, with one exception: an `answered` response naming a story the caller authored in the legacy SHALL also be accepted for the photo question of a photo attached to that story, because attaching the photo closes the question. A story given with an answer SHALL be one the caller authored that belongs to the legacy. Members below `advocate` SHALL be refused.

#### Scenario: Unknown question
- **WHEN** a contributor records a response for an identifier that is not among their open questions
- **THEN** the request is refused as not found and nothing is recorded

#### Scenario: Someone else's story
- **WHEN** a contributor records an answer naming a story another member wrote
- **THEN** the request is refused as invalid and nothing is recorded

#### Scenario: Admirer responds
- **WHEN** an `admirer` records a response
- **THEN** the request is refused and nothing is recorded

#### Scenario: Answer after the photo is attached
- **WHEN** a contributor attaches a photo to their own story and then records the photo question as answered with that story
- **THEN** the answer is recorded for that contributor

#### Scenario: Photo not on the named story
- **WHEN** a contributor records an answer for a photo question naming a story the photo is not attached to, or a story another member wrote, or puts the closed question away
- **THEN** the request is refused as not found and nothing is recorded

## ADDED Requirements

### Requirement: Photo questions follow media and story visibility
A `photo_untold` question SHALL be derived only from gallery photos the caller can see under the media read rule, and from attachments to stories the caller can read. A photo still being prepared SHALL NOT produce a question for anyone. An attachment the caller cannot see SHALL NOT remove or change a question, and SHALL NOT change the read's entity tag. A photo question's identifier SHALL be the same for every member and SHALL NOT reveal which photo it concerns.

#### Scenario: Photo the caller cannot see
- **WHEN** a photo is visible only through a story the caller cannot read
- **THEN** the caller receives no question about it

#### Scenario: Attached only to another member's personal story
- **WHEN** a gallery photo the caller can see is attached only to another member's `personal` story
- **THEN** the caller receives `photo_untold` for it, and the response is identical to the one before that story was attached, including its entity tag

#### Scenario: Photo still being prepared
- **WHEN** another member's newly uploaded photo is still being prepared
- **THEN** the caller receives no question about it

#### Scenario: Someone else's photo
- **WHEN** a contributor can see a gallery photo another member uploaded that no readable story carries
- **THEN** the contributor receives `photo_untold` for it

#### Scenario: Same photo, two members
- **WHEN** two contributors who can both see a photo with no readable story read questions
- **THEN** the `photo_untold` question about it has the same identifier for both, and the identifier does not contain the photo's identifier
