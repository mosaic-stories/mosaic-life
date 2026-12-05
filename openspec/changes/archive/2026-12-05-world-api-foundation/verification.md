# Verification record: world-api-foundation

## Local compose stack (tasks 18.1–18.6), 2026-11-29

### Setup

- Stack: compose `core-api` and `web` restarted on the working tree. Browsed through the local Traefik route `https://mosaic.m5.build-it.xyz`, which is `APP_URL`, so the CSRF origin check applies as normal.
- Members: two members of the legacy "Karen Hewitt", each driven in its own headless Chromium context.
  - `dev` is the creator.
  - `hewjoe` was added as `advocate` for this check, by a direct insert into the local database.
- Sessions were signed cookies minted inside `core-api` with `create_session_cookie`. No passwords were entered.
- The page's `EventSource` was wrapped to record every event received.
- **Extraction:** the local LiteLLM upstreams returned 500 ("Connection error") for both the embedding model (`Qwen3-Embedding-8B`) and the extraction model (`Qwen3.6-27B-MLX-8bit`). Story indexing therefore failed before extraction.
  - For each saved story, the model call was replaced by a fixed result passed through the real `_to_story_knowledge` mapping and `replace_story_knowledge` write path.
  - Everything from the knowledge write onward is what production runs: change log, head, watcher, stream, sync, UI.
  - The model call itself, and the time it takes, were not exercised. Recheck 18.1 with the models up.

### Results

| Task | Observed |
|---|---|
| 18.1 | `dev` had People & Places open. `dev` saved "Summers at the lake" from a second tab. The open section received `story.created` within about 4 s, before any knowledge existed. After the knowledge commit (Bernard Okafor, Lake Superior) it received three `claim.proposed` events, and **Bernard Okafor appeared 0.76 s after the commit** (2.1 s after the save), labelled "Suggested from Summers at the lake", with no reload. |
| 18.2 | `hewjoe`, in a separate browser context, pressed "Looks right" on Bernard Okafor. `dev`'s section received `claim.confirmed` and showed **"Confirmed by Joe Hewitt" 1.0 s after the click**, with no reload. |
| 18.3 | `hewjoe` saved a `personal` story naming Split Rock Lighthouse, and its knowledge was committed. Over the next 8 s, `dev`'s stream delivered **no event** and the section made **no request**. `dev`'s conditional snapshot request with its last ETag answered **304** with the same ETag, and the place never appeared on `dev`'s page. |
| 18.4 | Opening the section raised `core_api_world_event_streams` from 0 to 1. Closing the tab brought it back to 0 within a few milliseconds, well inside one heartbeat (25 s). The log recorded `world.events.opened`, then `world.events.closed` with `close_reason: disconnected`. |
| 18.5 | `dev` opened the section, switched to Stories, saved "Delphine at the wedding" (knowledge: Delphine Okafor) and switched back. **Only Delphine Okafor showed "New"**; Bernard Okafor and Lake Superior did not. There was no count and nothing on the tab. The data export (`POST /api/users/me/export`, then the download) contained `apps: [{app_id: "web", scope: "me", key: "details.last-seen", version: 5, value: "<ISO time>"}]`. |
| 18.6 | `core-api` was restarted with `WORLD_EVENTS_ENABLED=false` (a compose override, not `.env`). `/events` answered 503 and `/world` 200. The section loaded with no alert and no error text; the one stream attempt and its status probe both got 503. `hewjoe` confirmed Lake Superior meanwhile. On returning to the tab (`focus`), the section synced (a 304 followed by a 200 delta) and showed the confirmation 0.26 s later, with no reload. `core-api` was then restored to the default (flag on). |

### Side effects left in the local database

- `hewjoe` is an `advocate` of "Karen Hewitt".
- These stories remain:
  - three by `dev`: "Summers at the lake" twice (one without knowledge, from the first, aborted run) and "Delphine at the wedding";
  - one `personal` story by `hewjoe`.
- Their stub knowledge remains (qualifier text "stub").
- There are `web` app-state documents for both users.

## Staging (task 18.8), 2026-11-29

### Deploy

- PR #178 merged as `61fdb3a`. The release job registered `mosaic-staging-core-api:31` with the new image `staging-61fdb3a`. About 90 s later, the CDK deploy triggered by the same merge registered `:32` with the previous image `staging-ca67490`. It had read `/mosaiclife/staging/image-tag` before the release job updated it, so staging ran the old app code on the new schema.
- Commit `750b394` set `WORLD_EVENTS_ENABLED: "true"` for staging. Its CDK deploy finished before the release job, so `:34` came up with `staging-750b394` and the flag on.
- **The same race will happen on any merge to `main` that touches `infra/cdk`. Fix it before 18.9.**

### Check

- One member (the owner's Google account) used two tabs on stage.mosaiclife.me, from 19:04 to 19:30 UTC. Server-side evidence comes from `/mosaic/staging/core-api` and CloudWatch.
- **Confirmations:** seven "Looks right" marks, between 19:14:45 and 19:15:07. Each committed its claim with `world.changes.appended` (versions 2–8). The open stream sent 7 events and closed `disconnected` after 102 s. The owner saw each mark reflected in the other tab.
- **Story to screen:**
  - The story was created at 19:16:20. Its first extraction (19:16:22) found nothing, because the content was typed afterwards.
  - Autosaves while the title was being typed (19:16:42–19:17:10) each recorded `story.updated`. Later content-only autosaves recorded nothing.
  - The edit session closed at 19:20:44.6, and Bedrock extraction finished at 19:20:49.1: 4 people, 3 places, 3 events, 11 claims and 7 entities created. `claim.proposed` and `node.created` were appended in the same transaction (19:20:49.16).
  - The stream open since 19:20:48 sent 11 events, and the owner saw the details appear in the other tab without a reload.
- **Evolve accept:** accepting an Evolve draft at 19:21:51 appended `story.updated`, `claim.updated` and `node.updated` (the fan-out). Re-extraction at 19:21:56 appended `claim.proposed`, `claim.removed`, `claim.updated`, `node.created` and `node.removed`, followed by a confirmation at 19:22:04.
- **Tab switching:** at 19:25:08–19:25:11 there were three hide/show cycles. Each closed the stream (`disconnected`), refetched notifications on focus, synced (snapshot `not_modified`, 304) and opened a new stream (`resumed: false`, since a manual reopen can't send `Last-Event-ID`). The cycles stopped when the tab closed.
- **Load** in 5-minute averages:

  | Measure | Before | During |
  |---|---|---|
  | RDS `DatabaseConnections` (shared instance) | 2 | 7, steady (staging pool) |
  | RDS CPU | 4.2–4.7% | 4.2–4.7%, maximum 5.7% |
  | Staging core-api CPU | — | average 0.3–3.1%, peak 18% at the story save and extraction |

### Not covered in staging

- **Two-member scenarios:** another member's mark, and a `personal` story giving that member no event and a 304. Only one account was available, so these were verified locally only (18.2, 18.3).
- **10-minute hold:** the longest single stream was 180 s, so neither a 10-minute hold nor the 600 s lifetime close was observed.

### Owner sign-off, 2026-12-05

The owner validated the remaining staging checks for 18.8 and accepted them.

## Production (task 18.9), 2026-12-05

- Commit `6f0ad33` set `WORLD_EVENTS_ENABLED: "true"` for prod. It deployed after the CDK/release serialization fix (`88ef098`).
- The owner validated 18.1 in production and accepted it.
