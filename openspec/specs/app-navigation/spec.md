# app-navigation Specification

## Purpose

Defines which destinations the web app offers to signed-in members and to visitors, where retired or moved URLs lead, and which pages the site advertises to crawlers, so that nothing a person can reach is a placeholder or fabricated content.

## Requirements

### Requirement: Signed-in navigation offers only working destinations
Signed-in navigation SHALL offer exactly the My Mosaic destinations: Overview, Legacies, Stories, Media and Conversations. It SHALL NOT offer Explore, Community, Personal, or any destination that renders placeholder or fabricated content.

#### Scenario: Desktop header
- **WHEN** a signed-in member views any page at desktop width
- **THEN** the header shows a My Mosaic link and no Explore or Community entry

#### Scenario: My Mosaic sidebar
- **WHEN** a signed-in member opens Overview at desktop width
- **THEN** the sidebar lists Overview, Legacies, Stories, Media and Conversations, and nothing else

#### Scenario: Way back from a legacy page
- **WHEN** a signed-in member is on a legacy or story page at desktop width and selects the My Mosaic link
- **THEN** Overview opens

#### Scenario: Visitor sees no section navigation
- **WHEN** a signed-out visitor views any public page
- **THEN** the header shows the logo and Sign In, with no section navigation

### Requirement: Mobile navigation reaches each destination directly
At mobile widths, a signed-in member SHALL see a bottom bar that lists the five My Mosaic destinations and marks the current one as active. Selecting an item SHALL open that destination without an intermediate menu.

#### Scenario: One tap to a destination
- **WHEN** a signed-in member selects Stories in the bottom bar
- **THEN** the Stories page opens

#### Scenario: Active destination is marked
- **WHEN** a signed-in member is on the Legacies page at a mobile width
- **THEN** the Legacies item in the bottom bar is shown as active

#### Scenario: Bar fits a small phone
- **WHEN** the bottom bar is shown at a 375 pixel wide viewport
- **THEN** all five items are visible with readable labels and the page does not scroll horizontally

### Requirement: Retired URLs lead home
Requests for `/community`, `/explore`, any path under `/explore/`, and `/my/personal` SHALL resolve to the home route: Overview for a signed-in member and the public home page for a visitor. They SHALL NOT render an error page or placeholder content.

#### Scenario: Member follows an old Community bookmark
- **WHEN** a signed-in member opens `/community`
- **THEN** Overview is shown

#### Scenario: Visitor opens an old Explore link
- **WHEN** a signed-out visitor opens `/explore/legacies`
- **THEN** the public home page is shown

#### Scenario: Member opens the retired Personal page
- **WHEN** a signed-in member opens `/my/personal`
- **THEN** Overview is shown

### Requirement: Legacy gallery URL opens the legacy's Media section
`/legacy/{legacy_id}/gallery` SHALL redirect to that legacy's page with its Media section selected. What is shown SHALL be that legacy's own media, under the same access rules as the legacy page, and never sample content.

#### Scenario: Member opens a gallery URL
- **WHEN** a member of a legacy opens `/legacy/{legacy_id}/gallery`
- **THEN** the legacy page opens with the Media section selected and shows the media uploaded to that legacy

#### Scenario: Legacy with no media
- **WHEN** a member opens the gallery URL of a legacy that has no media
- **THEN** the Media section's empty state is shown

### Requirement: Media items in activity and favorites open the legacy's Media section
Selecting a media item in recent activity or in favorites SHALL open the Media section of the legacy that item belongs to.

#### Scenario: Favorited photo
- **WHEN** a member selects a favorited media item on Overview
- **THEN** the owning legacy's page opens with the Media section selected

#### Scenario: Media activity entry
- **WHEN** a member selects a media entry in recent activity
- **THEN** the owning legacy's page opens with the Media section selected

### Requirement: Public pages describe and link only to shipped surfaces
The How It Works page SHALL NOT describe Community, show example communities or member counts, or describe a persona that speaks as the person being remembered. The site footer SHALL NOT link to Community, and SHALL NOT carry an Explore Legacies link.

#### Scenario: Visitor reads How It Works
- **WHEN** a visitor reads the How It Works page
- **THEN** no section describes joining or creating communities and no community member counts appear

#### Scenario: No persona speaks as the person
- **WHEN** a visitor reads the personas section of How It Works
- **THEN** no "Digital Twin" persona is described or recommended

#### Scenario: Footer links
- **WHEN** anyone views the site footer
- **THEN** it contains no Community link and no Explore Legacies link

### Requirement: Crawler listings name only live public routes
`/sitemap.xml` SHALL NOT include `/community`, and `/robots.txt` SHALL NOT name `/community` in any rule.

#### Scenario: Sitemap
- **WHEN** a crawler fetches `/sitemap.xml`
- **THEN** it lists the home, About and How It Works pages and public legacies, and no `/community` URL

#### Scenario: Robots rules
- **WHEN** a crawler fetches `/robots.txt`
- **THEN** no line mentions `/community`

### Requirement: Public legacy discovery stays on the signed-out home page
The signed-out home page SHALL continue to list public legacies under its Explore Legacies heading.

#### Scenario: Visitor browses public legacies
- **WHEN** a signed-out visitor opens the home page and at least one public legacy exists
- **THEN** public legacies are listed and each opens its legacy page
