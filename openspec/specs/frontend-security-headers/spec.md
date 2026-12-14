## Purpose

Defines production security header requirements for the frontend web server.
## Requirements
### Requirement: Production CSP excludes non-production hosts
The production nginx configuration SHALL NOT include any Content-Security-Policy source that is not a genuine production origin (self, the configured S3/media hosts, and the Google profile-picture CDN).

#### Scenario: Dev-only host is absent from the production CSP
- **WHEN** the production CSP header is rendered by nginx
- **THEN** it SHALL NOT contain `s3.m5.build-it.xyz` or any other non-production development host

### Requirement: Production responses emit HSTS
Every production HTTPS response SHALL include a `Strict-Transport-Security` header. This covers responses nginx serves directly, as well as responses the load balancer routes straight to core-api: `/api/*` on the apex host, and everything on `api.mosaiclife.me`. nginx SHALL keep emitting the header on the responses it serves. The load balancer's HTTPS listener SHALL inject it where nginx is bypassed.

#### Scenario: HSTS header present on the main app response
- **WHEN** a client requests any path served by the production web app
- **THEN** the response SHALL include a `Strict-Transport-Security` header with a `max-age` of at least one year and `includeSubDomains`

#### Scenario: HSTS header present on API responses that bypass nginx
- **WHEN** a client requests `https://mosaiclife.me/api/...` or `https://api.mosaiclife.me/...` in production
- **THEN** the response SHALL include a `Strict-Transport-Security` header with a `max-age` of at least one year and `includeSubDomains`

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
