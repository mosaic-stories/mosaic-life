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
