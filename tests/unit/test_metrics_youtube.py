from __future__ import annotations

from datetime import date, datetime

import pytest
import respx
from sqlalchemy import select

from bscode_studio.config import Settings
from bscode_studio.db.models import SocialMetric, SocialPost, YouTubeProgress
from bscode_studio.db.session import make_engine, migrate, session_factory
from bscode_studio.metrics.accounts import readable
from bscode_studio.metrics.collect import collect_all
from bscode_studio.publish.youtube_auth import METRICS_TOKEN_FILE
from tests.metrics_support import (
    D1,
    NOW,
    FakeYouTube,
    google_error,
    mock_youtube,
    yt_token,
    yt_video,
)

KEY = "bscode_yt"


@pytest.fixture
def env():
    settings = Settings(_env_file=None, enable_youtube=True)
    engine = make_engine(settings.studio_db_path)
    migrate(engine)
    yield settings, session_factory(engine)
    engine.dispose()


def _collect(env, fake):
    settings, sf = env
    with respx.mock(assert_all_called=False) as router:
        mock_youtube(router, fake)
        [result] = collect_all(settings, sf, NOW, only={KEY})
    return result


def _all(sf, model):
    with sf() as s:
        return list(s.scalars(select(model)))


def _analytics(settings) -> None:
    yt_token(settings.secrets_dir, METRICS_TOKEN_FILE, "tok-metrics")


def test_the_channel_is_read_only_when_youtube_is_enabled():
    assert KEY not in [a.key for a in readable(Settings(_env_file=None))]
    assert readable(Settings(_env_file=None, enable_youtube=True))[-1].network == "youtube"


def test_without_the_publishing_token_nothing_is_requested(env):
    fake = FakeYouTube()
    assert _collect(env, fake).status == "not_connected"
    assert fake.calls == [] and _all(env[1], SocialMetric) == []


def test_subscribers_and_public_videos_with_the_publishing_token(env):
    settings, sf = env
    yt_token(settings.secrets_dir)
    result = _collect(env, FakeYouTube())
    assert result.status == "ok" and "Analytics" in result.detail
    [m] = _all(sf, SocialMetric)
    assert (m.account_key, m.network, m.metric_date) == (KEY, "youtube", D1)
    assert (m.followers, m.media_count, m.views, m.interactions) == (43, 4, None, None)
    posts = {p.external_id: p for p in _all(sf, SocialPost)}
    assert set(posts) == {"v1", "v3", "v4"}  # the private one is not public yet
    v1 = posts["v1"]
    assert (v1.caption_short, v1.media_type) == ("Bubble sort", "SHORT")
    assert v1.permalink == "https://youtube.com/shorts/v1"
    assert (v1.views, v1.likes, v1.comments, v1.shares) == (200, 5, 2, None)
    assert v1.published_at.replace(tzinfo=None) == datetime(2026, 12, 10, 17, 45)
    assert posts["v3"].caption_short == "Bogosort"
    assert posts["v4"].media_type == "VIDEO"
    assert posts["v4"].permalink == "https://www.youtube.com/watch?v=v4"


def test_what_analytics_does_not_give_stays_null(env):
    settings, sf = env
    yt_token(settings.secrets_dir)
    _collect(env, FakeYouTube())
    [p] = _all(sf, YouTubeProgress)
    assert (p.account_key, p.metric_date, p.uploads_90d) == (KEY, D1, 2)
    assert (p.shorts_views_90d, p.watch_minutes_365d) == (None, None)


def test_analytics_adds_daily_views_and_the_monetization_figures(env):
    settings, sf = env
    yt_token(settings.secrets_dir)
    _analytics(settings)
    fake = FakeYouTube()
    result = _collect(env, fake)
    assert (result.status, result.detail) == ("ok", "")
    days = {m.metric_date: m for m in _all(sf, SocialMetric)}
    assert (days[date(2026, 12, 20)].views, days[date(2026, 12, 20)].interactions) == (30, 4)
    assert days[date(2026, 12, 21)].interactions == 0
    assert days[date(2026, 12, 21)].followers is None and days[D1].followers == 43
    [p] = _all(sf, YouTubeProgress)
    # Only the Shorts feed is left out of watch hours: a Short opened from search does count.
    assert (p.shorts_views_90d, p.watch_minutes_365d) == (1200, 120)
    by = {c["metrics"]: c["dimensions"] for _, c in fake.calls if "ids" in c}
    assert by["engagedViews"] == "creatorContentType"
    assert by["estimatedMinutesWatched"] == "insightTrafficSourceType"
    asked = {k: (c["startDate"], c["endDate"], c["ids"]) for k, c in fake.calls if "ids" in c}
    assert asked["engagedViews"] == ("2026-09-24", "2026-12-22", "channel==UC1")
    assert asked["estimatedMinutesWatched"] == ("2025-12-23", "2026-12-22", "channel==UC1")


def test_an_analytics_failure_keeps_the_rest(env):
    settings, sf = env
    yt_token(settings.secrets_dir)
    _analytics(settings)
    fake = FakeYouTube()
    fake.reject = lambda kind, p: google_error(403, "accessNotConfigured") if "ids" in p else None
    result = _collect(env, fake)
    assert result.status == "partial" and "YouTube Analytics API" in result.detail
    assert "secret detail" not in result.detail
    assert len(_all(sf, SocialPost)) == 3
    assert _all(sf, YouTubeProgress)[0].watch_minutes_365d is None


def test_a_later_failure_does_not_erase_a_good_reading(env):
    settings, sf = env
    yt_token(settings.secrets_dir)
    _analytics(settings)
    fake = FakeYouTube()
    _collect(env, fake)
    fake.reject = lambda kind, p: google_error(500, "backendError") if "ids" in p else None
    _collect(env, fake)
    [p] = _all(sf, YouTubeProgress)
    assert (p.shorts_views_90d, p.watch_minutes_365d) == (1200, 120)


@pytest.mark.parametrize(("status", "expected"), [(401, "reconnect"), (500, "error")])
def test_a_rejected_channel_writes_nothing(env, status, expected):
    settings, sf = env
    yt_token(settings.secrets_dir)
    fake = FakeYouTube()
    fake.reject = lambda kind, p: google_error(status, "nope")
    assert _collect(env, fake).status == expected
    assert _all(sf, SocialMetric) == [] and _all(sf, YouTubeProgress) == []


def test_an_unfinished_upload_is_not_a_video(env):
    """YouTube lists it as public forever, with no length and no views."""
    settings, sf = env
    yt_token(settings.secrets_dir)
    fake = FakeYouTube()
    fake.videos.append(
        yt_video("v5", "A medias", "2026-12-01T00:00:00Z", "P0D", 0, upload="uploaded")
    )
    _collect(env, fake)
    assert "v5" not in {p.external_id for p in _all(sf, SocialPost)}
    assert _all(sf, YouTubeProgress)[0].uploads_90d == 2


def test_hidden_subscribers_are_not_a_zero(env):
    settings, sf = env
    yt_token(settings.secrets_dir)
    fake = FakeYouTube()
    fake.statistics = {"videoCount": "4", "hiddenSubscriberCount": True, "subscriberCount": "0"}
    _collect(env, fake)
    assert _all(sf, SocialMetric)[0].followers is None


def test_every_upload_of_the_last_90_days_counts_beyond_the_posts_limit(env):
    settings, sf = env
    settings.metrics_posts_limit = 1
    yt_token(settings.secrets_dir)
    fake = FakeYouTube()
    recent = [
        yt_video(f"r{n}", f"Corto {n}", "2026-12-01T00:00:00Z", "PT30S", 1) for n in range(60)
    ]
    old = [yt_video(f"o{n}", f"Viejo {n}", "2020-01-01T00:00:00Z", "PT30S", 1) for n in range(120)]
    fake.videos = recent + old
    _collect(env, fake)
    assert _all(sf, YouTubeProgress)[0].uploads_90d == 60
    assert len([k for k, _ in fake.calls if k == "playlistItems"]) == 2  # stops at the old ones
