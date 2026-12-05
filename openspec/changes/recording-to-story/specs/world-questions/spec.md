## MODIFIED Requirements

### Requirement: A contributor can read a legacy's open questions
The World API SHALL offer a read for one legacy that returns open questions for the caller. Each question SHALL carry a stable identifier, its text, its lens (or none), whether it is a gap question or a starter, the ways it can be answered (`story`, `conversation`, `recording`), and for a gap question the rule, the entity it concerns when there is one, and a written reason. The read SHALL return at most `limit` questions (default 3, maximum 20) and SHALL say whether more exist without stating how many.

#### Scenario: Contributor asks
- **WHEN** an `advocate` reads the questions for a legacy that has no home described
- **THEN** the response includes a gap question with rule `no_home`, no entity, a reason, and answer types `story`, `conversation` and `recording`

#### Scenario: More questions than the limit
- **WHEN** a legacy has six open questions for the caller and the caller asks with the default limit
- **THEN** three questions are returned, `has_more` is true, and no count appears anywhere in the response

## ADDED Requirements

### Requirement: A question can be answered by a recording
A contributor SHALL be able to answer an open question by recording. The recording capture SHALL name the question. When the capture creates its draft and the question is still open for that member, the question SHALL be recorded as answered with that draft. This SHALL follow the same rules as any other answer: the response SHALL change nothing other members receive and nothing in the legacy's knowledge.

#### Scenario: Answered by recording
- **WHEN** a contributor records an answer to an open question and its draft is created
- **THEN** that question is not returned to them again, another contributor still receives it, and no world change is recorded for the response

#### Scenario: Question no longer open
- **WHEN** a recording capture names a question that is no longer open for the member when its draft is created
- **THEN** the draft is created and no response is recorded
