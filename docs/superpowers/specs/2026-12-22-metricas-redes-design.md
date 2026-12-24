# Daily Instagram and Facebook metrics — design

Date: 2026-12-22. Status: approved by task brief. User-facing contract and manual steps: [docs/metricas-redes.md](../../metricas-redes.md).

## Goal

Read, once a day, the growth metrics of Edgar's Instagram accounts and Facebook page into two tables of `studio.db`. A separate dashboard reads them read-only. Deterministic, no LLM, no publishing, read requests only.

## Rules

- What Meta does not deliver is `NULL`, never `0`.
- Running twice never duplicates rows, and a later `NULL` never erases a stored value.
- An account that is not connected or that fails never stops the other accounts or the nightly batch.
- Tokens live only in `secrets_dir` (`token_store.save_json_atomic`). Never in the database, logs, error messages or the repo.

## Amendment 2026-12-24: Instagram through its page

Every brand Instagram is now linked to a page that one Facebook account manages, so one Facebook login reads them all. This replaces what the sections below say about the Facebook login.

- Registry value `instagram_page[:<page id or name>]` → `Account(network="instagram", via_page=True)`. `Account.login` is `facebook` for pages and for these accounts, `instagram` otherwise; it decides the dialog, the callback and the required settings. Tables keep `network="instagram"`.
- `FB_SCOPES` adds `instagram_basic,instagram_manage_insights,business_management` and drops `pages_manage_engagement` (write permission, only for Reel insights).
- `facebook_exchange_code(settings, code, accounts) -> dict[key, AccountToken]`: one `me/accounts` request with `instagram_business_account{id,username}`; accounts whose page is missing are left out.
- The Facebook callback connects every `login == "facebook"` account. If the requested one is missing it answers 400 naming its page; the others stay connected.
- `AccountToken.via_page`: read from `graph.facebook.com` with the page token in the header, profile at `{ig_id}` instead of `me`, never refreshed.

## Settings (`config.py`)

| Field | Env | Default |
|---|---|---|
| `metrics_accounts: dict[str, str]` | `METRICS_ACCOUNTS` (JSON) | `{"bscode": "instagram", "marca_uno": "instagram", "marca_ia": "instagram", "personal": "instagram", "bscode_fb": "facebook"}` |
| `metrics_posts_limit: int` (1..100) | `METRICS_POSTS_LIMIT` | `30` |
| `ig_app_id: str \| None` | `IG_APP_ID` | none |
| `ig_app_secret: SecretStr \| None` | `IG_APP_SECRET` | none |
| `ig_redirect_uri: str \| None` | `IG_REDIRECT_URI` | none |
| `meta_metrics_redirect_uri: str \| None` | `META_METRICS_REDIRECT_URI` | none |

Blank values count as none (like `meta_app_id`). `.env.example` documents the new variables with placeholders.

A registry value is `"<network>"` or `"<network>:<expected>"`. For Instagram `expected` is the username the account must have; for Facebook it is the page id or name (without it: `meta_page_id`, else `meta_page_name`). Keys match `^[a-z0-9_]{1,32}$`. An invalid entry is skipped with a warning.

## Package `bscode_studio/metrics/`

### `accounts.py`

- `Account(key: str, network: str, expected: str | None = None)` frozen dataclass.
- `registry(settings) -> list[Account]`, in configuration order.
- `AccountToken(network, account_id, username, access_token, expires_at: datetime | None = None, refreshed_at: datetime | None = None, revoked_at: datetime | None = None)` dataclass, aware UTC datetimes.
- `token_path(secrets_dir, key)` → `secrets_dir / f"metrics_{key}.json"`.
- `save_token(secrets_dir, key, token)` (creates the directory), `load_token(secrets_dir, key) -> AccountToken | None` (None when missing or unreadable), `delete_token(secrets_dir, key) -> bool`, `mark_revoked(secrets_dir, key, now=None)`.
- `ConnectRefused(ValueError)` and `connect(settings, account, token) -> None`: refuses (saving nothing) when an Instagram `expected` username differs (case-insensitive, leading `@` ignored) or when another registry account of the same network already holds that `account_id`; otherwise saves. The message is in Spanish and names the other key or the expected username.

### `oauth.py`

- `IG_SCOPES = "instagram_business_basic,instagram_business_manage_insights"`.
- `FB_SCOPES = "pages_show_list,pages_read_engagement,read_insights,pages_manage_engagement"` (the last one is listed by Meta as a requirement of `video_insights`, used for Reels).
- `instagram_auth_url(settings, state)`: `https://www.instagram.com/oauth/authorize` with `client_id=ig_app_id`, `redirect_uri=ig_redirect_uri`, `response_type=code`, `scope=IG_SCOPES`, `state`, `force_reauth=true` (so each account can be chosen).
- `instagram_exchange_code(settings, code, http=None, now=None) -> AccountToken`:
  1. strip a trailing `#_` from the code;
  2. `POST https://api.instagram.com/oauth/access_token` form `client_id, client_secret, grant_type=authorization_code, redirect_uri, code`; the body is `{"data": [{...}]}` in the docs, accept a flat object too;
  3. `GET https://graph.instagram.com/access_token?grant_type=ig_exchange_token&client_secret=..&access_token=..` → `access_token`, `expires_in`;
  4. `GET https://graph.instagram.com/{meta_graph_version}/me?fields=user_id,username&access_token=..`.
  Result: `network="instagram"`, `account_id=user_id` (str), `refreshed_at=now`, `expires_at=now+expires_in`.
- `instagram_refresh(token, http=None, now=None) -> AccountToken`: `GET https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token=..`; new token, `expires_at`, `refreshed_at`.
- `facebook_auth_url(settings, state)`: the existing Facebook dialog with `FB_SCOPES` and `meta_metrics_redirect_uri`.
- `facebook_exchange_code(settings, code, expected=None, http=None, now=None) -> AccountToken`: code → short → long user token (reuse `publish/meta_auth.py`, which may be refactored without changing its behaviour), `me/accounts`, pick the page by `expected` (id or name), else `meta_page_id`, else `meta_page_name`. The "page not found" message names the wanted page. Stores the page token; `account_id`=page id, `username`=page name, `expires_at=None`.
- `KeyStateStore(ttl=600, clock=time.monotonic)`: `issue(key) -> state`, `consume(state) -> key | None`, single use.
- Failures raise `AuthMissing` with a Spanish message without codes, secrets, tokens or URLs. Missing configuration names the missing variables.

Transport: `publish/meta_graph.GraphClient` gains `host: str = GRAPH_HOST` and `token_in_query: bool = False`. Instagram uses `host="https://graph.instagram.com"` and `token_in_query=True` (the documented way, `access_token=`); Facebook keeps the `Authorization` header. Publishing behaviour does not change.

### `collect.py`

- `Result(key: str, network: str, status: str, detail: str = "")`, status one of `ok`, `partial`, `not_connected`, `reconnect`, `error`. `detail` is short Spanish text without secrets.
- `collect_all(settings, session_factory, now: datetime, http: httpx.Client | None = None, only: set[str] | None = None) -> list[Result]`, in registry order. `only` restricts the keys. It never raises because of one account.

Per account:

1. No token → `not_connected` (no request). `revoked_at` or `expires_at <= now` → `reconnect` (no request).
2. Instagram: when `refreshed_at` is missing or 7 days old or more, refresh and save; a refresh failure only logs a warning.
3. Account row and posts are independent sections: a non-auth failure in one marks `partial` and keeps the rest. Nothing readable at all (profile request fails) → `error`.
4. Graph error 190 (`MetaAuthError`) → `mark_revoked`, status `reconnect`, stop that account.
5. A retryable error inside the posts loop stops that loop.

Days: with `today` = date of `now` in `settings.timezone`, the row for `today-1` receives the profile snapshot; `today-1`, `today-2`, `today-3` receive insights (Meta may deliver them up to 48 h late). Rows for `today-2` and `today-3` are created only when at least one insight value arrived. Values for days outside this window are ignored.

Upsert: `social_metrics.followers` and `media_count` keep the first stored value; every other column takes the new value when it is not `NULL`. `fetched_at = now` on every row touched.

#### Instagram requests (`access_token` in the query)

- `GET me?fields=user_id,username,followers_count,media_count`.
- Per day: `GET {user_id}/insights?metric=reach,views,total_interactions&period=day&metric_type=total_value&since=<local midnight>&until=<next local midnight>` (Unix seconds); value in `data[].total_value.value`; empty `data` → `NULL`. On Graph error 100 ask each metric alone; a metric rejected alone stays `NULL` and does not make the account `partial`. `total_interactions` → `interactions`.
- `GET {user_id}/media?fields=id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count&limit=<metrics_posts_limit>`; on error 100 retry without `caption,media_product_type`.
- Per post: `GET {id}/insights?metric=reach,views,likes,comments,saved,shares` (value in `data[].values[0].value`); on a non-retryable, non-auth error retry without `views`; if that fails too, keep the post with what the list gave. `likes`/`comments` fall back to `like_count`/`comments_count`. `saved` → `saves`.
- `media_type` stored: `REELS` when `media_product_type` is `REELS`, else `media_type`.

#### Facebook requests (header token)

- `GET {page_id}?fields=followers_count`. `media_count` is always `NULL`.
- One request for the range: `GET {page_id}/insights?metric=page_total_media_view_unique,page_media_view,page_post_engagements&period=day&since=<PT midnight of today-3>&until=<now>`; on error 100 ask each metric alone (same rule). `reach`, `views`, `interactions` in that order. The day of a value is `(end_time in America/Los_Angeles).date() - 1`.
- Posts: `GET {page_id}/published_posts?fields=id,message,permalink_url,created_time,attachments{media_type},shares,comments.limit(0).summary(true),reactions.limit(0).summary(true)&limit=N`; on a non-retryable, non-auth error retry with `id,message,permalink_url,created_time`. `likes` = reactions total, `comments` = comments total, `shares` = `shares.count`, `saves` = `NULL`, `media_type` = `attachments.data[0].media_type` upper-cased.
- Post insights: `GET {id}/insights?metric=post_total_media_view_unique,post_media_view` → `reach`, `views`.
- Reels (not included in Page posts): `GET {page_id}/video_reels?fields=id,description,permalink_url,created_time,updated_time&limit=N`; on a non-retryable, non-auth error retry with `id,description,updated_time`. `media_type="REELS"`, relative `permalink_url` is prefixed with `https://www.facebook.com`.
- Reel insights: `GET {id}/video_insights?metric=blue_reels_play_count,post_impressions_unique,post_video_likes_by_reaction_type,post_video_social_actions`; on a non-retryable, non-auth error retry without `post_impressions_unique`. `views` = plays, `reach` = impressions unique, `likes` = sum of the reaction map, `comments`/`shares` = `COMMENT`/`SHARE` keys of the actions map (absent → `NULL`), `saves` = `NULL`.

Common: `caption_short` = caption with whitespace collapsed, first 140 characters (empty → `NULL`). `published_at` from an ISO string (`+0000`) or epoch seconds; `updated_time` is never used as publication date. Non-numeric values → `NULL`.

## Database (`db/models.py`, migration `0003`)

Column names are a contract with the dashboard. No extra columns.

- `social_metrics` (`SocialMetric`): `account_key` String(32), `network` String(16), `metric_date` Date — primary key on the three; `followers`, `media_count`, `reach`, `views`, `interactions` Integer nullable; `fetched_at` DateTime not null.
- `social_posts` (`SocialPost`): `account_key` String(32) not null, `network` String(16), `external_id` String(128) — primary key on (`network`, `external_id`); `permalink` Text, `caption_short` String(140), `media_type` String(32), `published_at` DateTime nullable; `reach`, `views`, `likes`, `comments`, `saves`, `shares` Integer nullable; `fetched_at` DateTime not null.

Datetimes use `UtcDateTime` (naive UTC in SQLite).

## CLI and nightly batch

- `bscode-studio metrics collect [--account KEY]...`: one line per account `key network status detail`. Exit 1 if any result is `error`, `partial` or `reconnect`; 0 otherwise. Unknown `--account` → exit 2. `cli.py` imports `bscode_studio.metrics.collect` inside the functions that use it.
- `bscode-studio batch` runs the collection after the drafts, also when the batch setup or the batch itself fails; a collection failure is logged and never changes the batch result. Drafts ids stay the last lines of the output. Accounts that are not connected log nothing at INFO or above.

## Panel

- `web/routes/auth_metrics.py`: `GET /auth/metrics/{key}/start` (404 unknown key, 400 naming missing variables, else 302), `GET /auth/metrics/instagram/callback`, `GET /auth/metrics/facebook/callback`, `POST /auth/metrics/{key}/disconnect` (303 to `/status`). Success → 302 `/status?metrics=<key>`. Errors → 400 with a small HTML page like `auth_meta.py` (the cancelled case says "cancelada"). A callback rejects a state issued for an account of the other network.
- `app.state.metrics_states = KeyStateStore()`.
- Status page: a "Métricas" section listing every registry account, each as one `<li id="metrics-{key}">` (no nested lists): key, network, state (`Conectado` with the username / `Reconectar` / `Sin conexión`), date of the last reading (`YYYY-MM-DD` in the studio timezone, from `max(fetched_at)`), a connect link to `/auth/metrics/{key}/start` and, when connected, a disconnect button. It must pass the existing accessibility and phone tests (44 px targets, chips with text, no colour-only state).
