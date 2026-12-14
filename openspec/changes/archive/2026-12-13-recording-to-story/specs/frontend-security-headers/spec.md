## ADDED Requirements

### Requirement: Audio playback sources are allowed
The production and development Content-Security-Policy SHALL include a `media-src` directive allowing the app's own origin, `blob:` URLs and the media storage host, and no other source. Every location in the production nginx configuration that sets the policy SHALL set the same value.

#### Scenario: Playing an attached recording
- **WHEN** a reader plays a recording whose content URL redirects to the media storage host
- **THEN** the browser loads it without a Content-Security-Policy violation

#### Scenario: Listening back before upload
- **WHEN** a member listens back to a recording held in the browser as a `blob:` URL
- **THEN** the browser plays it without a Content-Security-Policy violation

#### Scenario: Policy copies agree
- **WHEN** the production nginx configuration is rendered
- **THEN** every `Content-Security-Policy` header it sets carries the same `media-src` value

### Requirement: The microphone is allowed only for the app's own origin
Production responses for the web app SHALL carry a `Permissions-Policy` header that allows the microphone for the app's own origin and for no other origin, including embedded frames.

#### Scenario: Header present
- **WHEN** a client requests any page of the production web app
- **THEN** the response carries a `Permissions-Policy` header whose `microphone` entry is `(self)`
