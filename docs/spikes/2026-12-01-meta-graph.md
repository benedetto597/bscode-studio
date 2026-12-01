# Spike: Meta Graph API for Reels (2026-12-01)

Run against the real account (Page BSCode, IG @bscode.dev) with the stored Page token. **Nothing was published.**
- The IG containers were left unpublished; they expire after 24 h.
- The FB test videos were deleted (`DELETE /{video_id}` returned 200).

## Results

| Item | Result |
|---|---|
| Graph version | `v23.0` works for page, IG user, `media`, `video_reels`; default kept |
| IG container | `POST /{ig_user_id}/media` with `media_type=REELS, upload_type=resumable, caption, share_to_feed=true, thumb_offset=1000` returns 200. `thumb_offset` is accepted. |
| IG upload | `POST rupload.facebook.com/ig-api-upload/v23.0/{container}` with `Authorization: OAuth <token>`, `offset`, `file_size` returns `{"success":true}` |
| IG status | `status_code=FINISHED` within ~1 s for a 5 s clip. `status` text: "Finished: Media has been uploaded and it is ready to be published." |
| FB start | `POST /{page_id}/video_reels` with `upload_phase=start` **in the body** works and returns `video_id` and `upload_url` |
| FB status shape | `status.video_status` + `status.uploading_phase.status` + `processing_phase.status` + `publishing_phase.status` (+ `copyright_check_status`), as assumed in `facebook.py` |
| FB after upload, before finish | `video_status=upload_complete`, uploading `complete`, processing `not_started`, publishing `not_started`. This confirms the "done only if publishing complete / published" rule before finish. |
| FB permalink | relative (`/<page_id>/videos/<video_id>`). The code prefixes `https://www.facebook.com` |

## Bug found and fixed

`GraphClient.rupload` streamed the body, so it went out chunked without `Content-Length`. Meta rejects that with HTTP 400:

> Invalid Header format: expected either both Content-Length and X-Entity-Length, or Transfer-Encoding alone

The fix sends the body as bytes, so `Content-Length` is set. `_parse` now also surfaces rupload's `debug_info.message`. Re-running against the real API gives `success: true` on both endpoints.

## Not verified (needs a real publish — Task 9)

- That IG reports `PUBLISHED` right after `media_publish`, which the `igp:` resume relies on.
- FB `video_status` after `finish` (expected `ready` → `published`).
