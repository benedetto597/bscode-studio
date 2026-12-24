"""Per-Short retention: what the nightly reading stores for the learning step."""

from __future__ import annotations

import pytest
import respx
from sqlalchemy import select

from bscode_studio.config import Settings
from bscode_studio.db.models import ShortResult, YouTubeProgress
from bscode_studio.db.session import make_engine, migrate, session_factory
from bscode_studio.metrics.collect import collect_all
from bscode_studio.publish.youtube_auth import METRICS_TOKEN_FILE
from tests.metrics_support import NOW, FakeYouTube, google_error, mock_youtube, yt_token, yt_video

KEY = "bscode_yt"
FEED = "views,engagedViews,averageViewPercentage"
CURVE = "audienceWatchRatio"


@pytest.fixture
def env():
    settings = Settings(_env_file=None, enable_youtube=True)
    engine = make_engine(settings.studio_db_path)
    migrate(engine)
    yt_token(settings.secrets_dir)
    yt_token(settings.secrets_dir, METRICS_TOKEN_FILE, "tok-metrics")
    yield settings, session_factory(engine)
    engine.dispose()


def _collect(env, fake):
    settings, sf = env
    with respx.mock(assert_all_called=False) as router:
        mock_youtube(router, fake)
        [result] = collect_all(settings, sf, NOW, only={KEY})
    return result


def _rows(sf) -> dict[str, ShortResult]:
    with sf() as s:
        return {r.external_id: r for r in s.scalars(select(ShortResult))}


def test_the_feed_is_kept_apart_from_the_other_sources(env):
    fake = FakeYouTube()
    assert _collect(env, fake).status == "ok"
    rows = _rows(env[1])
    assert set(rows) == {"v1", "v3"}  # v2 is private and v4 is a long video
    v1 = rows["v1"]
    assert (v1.account_key, v1.feed_views, v1.feed_engaged_views) == (KEY, 65, 21)
    assert v1.feed_watched_pct == pytest.approx(56.63)
    assert (v1.views, v1.engaged_views) == (83, 25)
    # weighted by the views that stayed, as YouTube does
    assert v1.watched_pct == pytest.approx((56.63 * 21 + 179.73 * 2 + 85.26 * 2) / 25, abs=0.01)
    assert v1.retention == [1.2, 0.8, 0.5, 0.3]
    assert v1.fetched_at == NOW


def test_one_request_for_every_short_and_one_curve_each(env):
    fake = FakeYouTube()
    _collect(env, fake)
    feed = [p for k, p in fake.calls if k == FEED]
    curves = [p for k, p in fake.calls if k == CURVE]
    assert len(feed) == 1
    assert feed[0]["dimensions"] == "video,insightTrafficSourceType"
    assert set(feed[0]["filters"].removeprefix("video==").split(",")) == {"v1", "v3"}
    assert (feed[0]["startDate"], feed[0]["endDate"]) == ("2025-12-23", "2026-12-22")
    assert sorted(p["filters"] for p in curves) == ["video==v1", "video==v3"]
    assert {p["dimensions"] for p in curves} == {"elapsedVideoTimeRatio"}


def test_only_the_newest_sixty_shorts_of_the_last_year_are_read(env):
    fake = FakeYouTube()
    fake.videos = [
        yt_video(f"r{n:02d}", f"Corto {n}", "2026-12-01T00:00:00Z", "PT30S", 1) for n in range(70)
    ] + [yt_video("old", "Viejo", "2020-01-01T00:00:00Z", "PT30S", 1)]
    fake.sources = [[f"r{n:02d}", "SHORTS", 30, 6, 40.0] for n in range(70)]
    _collect(env, fake)
    [feed] = [p for k, p in fake.calls if k == FEED]
    asked = feed["filters"].removeprefix("video==").split(",")
    assert len(asked) == 60 and "old" not in asked


def test_a_short_without_feed_views_has_no_invented_zero(env):
    fake = FakeYouTube()
    fake.sources = [["v1", "YT_SEARCH", 4, 1, 50.0], ["v3", "SHORTS", 30, 0, 0]]
    _collect(env, fake)
    rows = _rows(env[1])
    v1, v3 = rows["v1"], rows["v3"]
    assert (v1.feed_views, v1.feed_engaged_views, v1.feed_watched_pct) == (None, None, None)
    assert (v1.views, v1.engaged_views) == (4, 1)
    # nobody stayed: the share is a real zero, how much they watched is unknown
    assert (v3.feed_views, v3.feed_engaged_views, v3.feed_watched_pct) == (30, 0, None)


def test_a_missing_curve_does_not_lose_the_rest(env):
    fake = FakeYouTube()

    def reject(kind, params):
        if kind == CURVE and params["filters"] == "video==v1":
            return google_error(500, "backendError")
        return None

    fake.reject = reject
    result = _collect(env, fake)
    rows = _rows(env[1])
    assert rows["v1"].retention is None and rows["v1"].feed_views == 65
    assert rows["v3"].retention == [1.0, 0.4]
    assert result.status == "partial"


def test_a_later_failure_keeps_the_last_good_reading(env):
    fake = FakeYouTube()
    _collect(env, fake)
    fake.reject = lambda k, p: google_error(500, "backendError") if k in (FEED, CURVE) else None
    result = _collect(env, fake)
    assert result.status == "partial"
    v1 = _rows(env[1])["v1"]
    assert v1.feed_views == 65 and v1.retention == [1.2, 0.8, 0.5, 0.3]
    with env[1]() as s:  # the channel figures were still read
        assert s.scalars(select(YouTubeProgress)).one().shorts_views_90d == 1200


def test_nothing_is_asked_when_there_are_no_shorts(env):
    fake = FakeYouTube()
    fake.videos = [yt_video("v4", "Clase", "2026-12-01T12:00:00Z", "PT14M3S", 900)]
    assert _collect(env, fake).status == "ok"
    assert not [k for k, _ in fake.calls if k in (FEED, CURVE)]
    assert _rows(env[1]) == {}
