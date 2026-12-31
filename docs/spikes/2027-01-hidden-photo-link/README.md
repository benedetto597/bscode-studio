# Can Instagram take a photo from a hidden Facebook Page photo?

Checked on 2026-12-31 with Graph API v23.0 and the BSCode Page. Nothing was published.

**Yes.** Instagram only takes photos from a public link, and the studio is not on the internet. A photo uploaded to the Page with `published=false` and `temporary=true` gives a link (`GET /{photo}?fields=images`) that Instagram accepts.

| Checked | Result |
| --- | --- |
| Photo sent | 1440x1800, 1.91 MB |
| Photo that Facebook serves | 1440x1800, 1.77 MB, mean difference of 2.8 out of 255 per channel |
| Container for a single photo | `FINISHED` at once |
| Container for a carousel photo | `FINISHED` in 1 s |
| Carousel video of 55 s, sent with `upload_type=resumable` | `FINISHED` in 1 s |
| Carousel video of 75 s | Refused twice: `ProcessingFailedError`, and the container was still `IN_PROGRESS` after four minutes |
| Hidden photo | Deleted, and a later read no longer finds it |

So the art section takes photos this way and cuts carousel videos at 55 seconds, the longest length checked. The exact limit is somewhere between 55 and 75 seconds.

`check.py` repeats the check. It never calls `media_publish`, always deletes the photo and prints no ids, links or tokens.
