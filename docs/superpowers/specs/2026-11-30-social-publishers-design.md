# Social publishers (Instagram Reels, Facebook Reels, TikTok) — Design

Date: 2026-11-30 · Status: draft for Edgar's approval (not implemented) · Parent: `2026-11-23-bscode-studio-design.md` §9 (phase 2)

## 1. Intent

Replace today's manual publish packages for Instagram, Facebook and TikTok with official-API publishers, reusing the exact contract and safety rules already proven with YouTube. Accounts are ready or nearly ready:
- Instagram **bscode.dev**: a Business account linked to the Facebook Page **BSCode**.
- TikTok **bscode.dev**: in progress.

The Meta developer app is being created.

Non-goals: browser automation, scraping, any unofficial endpoint, cross-posting through third-party SaaS.

## 2. Contract (unchanged)

Every adapter implements the existing `Publisher` protocol (`publish/base.py`):
- `submit(ctx: PublishContext) -> PublishResult`
- `check(external_id) -> PublishResult`

Errors are `PublishError(message, retryable)`. The pipeline rules from Task 16 apply as-is:
- atomic claim;
- never re-submit when `external_id` exists (reconcile with `check()`);
- backoff 60/600/3600 s;
- warnings go to Events;
- failed-without-id rows can be rescheduled.

Feature flags `ENABLE_INSTAGRAM`, `ENABLE_FACEBOOK`, `ENABLE_TIKTOK`. When a flag is off, that platform keeps the `ManualPublisher`.

Scheduling: these APIs either have no native schedule or one we don't need. The **publisher loop** submits each publication at `scheduled_at` (`pending → publishing → published`, plus `scheduled → publishing` where useful).

## 3. Auth (one-time, from the panel, tailnet only)

| Platform | Flow | Callback | Tokens stored in `BSCODE_SECRETS_DIR` |
|---|---|---|---|
| Meta (IG + FB) | Facebook Login, authorization code, `state` CSRF | `https://<host>.ts.net/auth/meta/callback` | long-lived user token (60 days) → **Page access token** (no expiry while the user token/app stay valid) + `ig_user_id`, `page_id` → `meta_token.json` |
| TikTok | Login Kit v2, authorization code + PKCE, `state` | `https://<host>.ts.net/auth/tiktok/callback` | access token (~24 h) + refresh token (~365 days) → `tiktok_token.json`, auto-refresh |

**Callback routes:** the proposed `https://benedetto.tail40eac4.ts.net/auth/meta/callback` and `/auth/tiktok/callback` are confirmed.
- They work because OAuth redirects go through the browser. Meta and TikTok never need to reach the laptop; the browser just has to be on the tailnet (PC or S23).
- Both are exact-match redirect URIs: register them exactly, with no trailing slash.
- The panel adds `GET /auth/{meta|tiktok}/start` and `GET /auth/{meta|tiktok}/callback`. These GETs are the only routes outside the same-origin POST rule, and they are protected by a one-time `state` that expires after 10 minutes.

Scopes (verify against the app dashboards before implementation):
- **Meta:** `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `business_management`.
- **TikTok:** `user.info.basic`, `video.upload` (inbox/draft). Add `video.publish` (direct post) only after the app audit.

App review: Meta apps in Development mode can publish to accounts with a role on the app (Edgar's own), which is enough for a single user. TikTok's unaudited apps can only Direct-Post privately, so the MVP uses **inbox upload**: the video lands as a draft and Edgar taps Post in the TikTok app.

## 4. Adapters

**InstagramReelsPublisher** (Graph API, Facebook-Login flavour, `graph.facebook.com/<version>`):
1. `POST /{ig_user_id}/media` with `media_type=REELS`, `upload_type=resumable`, `caption`, `share_to_feed=true`, and the cover via `cover_url` or `thumb_offset`. Returns the container id.
2. `POST https://rupload.facebook.com/ig-api-upload/<version>/{container_id}` with the file bytes (headers `offset`, `file_size`). No public URL is needed.
3. Poll `GET /{container_id}?fields=status_code` until `FINISHED` (bounded, `ERROR` maps to failed).
4. `POST /{ig_user_id}/media_publish?creation_id=…` returns the media id, which becomes `external_id`. The permalink comes from `GET /{media_id}?fields=permalink`.

**FacebookReelsPublisher** (Page):
1. `POST /{page_id}/video_reels?upload_phase=start` returns `video_id`.
2. `POST https://rupload.facebook.com/video-upload/<version>/{video_id}` with the bytes.
3. `POST /{page_id}/video_reels?upload_phase=finish&video_state=PUBLISHED&description=…`.
4. `check()` reads `GET /{video_id}?fields=status,permalink_url`.

**TikTokInboxPublisher** (Content Posting API v2):
1. `POST /v2/post/publish/inbox/video/init/` with `source_info={source: FILE_UPLOAD, video_size, chunk_size, total_chunk_count}` returns `publish_id` and `upload_url`.
2. `PUT upload_url` once per chunk, with a `Content-Range` header.
3. `check()` polls `POST /v2/post/publish/status/fetch/`. When the status says it was sent to the inbox, the publication becomes **`manual`** ("open TikTok to post"). Edgar then marks it published with its URL, as with today's manual packages.
4. Phase 2b (after audit): `/v2/post/publish/video/init/` direct post with `post_info` (`title`, `privacy_level`, `is_aigc` for synthetic voice).

Shared:
- An `httpx` client with timeouts.
- Chunked uploads with resume.
- Retryable errors: 5xx, 429, network. Non-retryable: other 4xx, auth, policy.
- The same "never lose the id after the container or video is created" rule as YouTube: once a container, video id or `publish_id` exists, it is saved in `external_id` immediately, before the upload finishes, so a crash reconciles instead of creating a duplicate.

## 5. Captions, covers, disclosure

- Captions come from the existing bilingual `build_caption` (≤2200 chars, 3–5 hashtags).
- Covers come from the thumbnail PNG, as IG `cover_url`, which must be a public URL. Options:
  - (a) the `thumb_offset` frame (the default);
  - (b) later, a cover hosted in `bscode-examples` raw.
- Synthetic voice: TikTok `is_aigc=true` once direct post is available. Meta has no API label for this, so the disclosure goes in the caption text, as today.

## 6. Panel / ops changes

- Status page: per-platform token status and expiry, plus a "Connect Meta" / "Connect TikTok" button.
- Doctor: token checks.
- The publisher loop refreshes the TikTok token before expiry, and warns at 7 days before the Meta user-token expiry. That warning is only needed if the Page token derivation fails.

## 7. Testing

- `respx`-mocked HTTP for each adapter: request shapes, chunking, polling, retry/non-retry mapping, never losing the id.
- OAuth callback tests: `state` mismatch → 400, token exchange mocked, file written atomically, no tokens in logs (the redaction already masks `code` and `state`).
- No network in CI.

## 8. Open items to verify before coding (fixed during the plan's spike task)

1. Exact Graph API version and whether `rupload` resumable upload is available for IG Reels on this account.
2. Meta app permissions in Development mode for the Page and the IG account.
3. TikTok sandbox vs production and whether inbox upload needs the app to be live.
4. The IG `cover_url` requirement: is a public URL mandatory, or is `thumb_offset` enough?

## 9. What Edgar needs to provide

- **Meta app:**
  - Facebook Login product with the redirect URI above.
  - The app id and secret go in `.env` as `META_APP_ID` and `META_APP_SECRET`.
  - His FB user must have a role on the app.
- **TikTok app:**
  - Login Kit + Content Posting API with the redirect URI above.
  - The client key and secret go in `.env` as `TIKTOK_CLIENT_KEY` and `TIKTOK_CLIENT_SECRET`.
  - Terms and Privacy URLs: the existing gh-pages pages.
