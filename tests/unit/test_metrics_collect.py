from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

import pytest
import respx
from sqlalchemy import select

from bscode_studio.config import Settings
from bscode_studio.db.models import SocialMetric, SocialPost
from bscode_studio.db.session import make_engine, migrate, session_factory
from bscode_studio.metrics.accounts import load_token
from bscode_studio.metrics.collect import collect_all
from tests.metrics_support import (
    D1,
    D2,
    D3,
    NOW,
    FakeFacebook,
    FakeInstagram,
    fb_token,
    graph_error,
    ig_token,
    mock_facebook,
    mock_instagram,
    mock_instagram_by_page,
    read_token_file,
)


@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None)
    engine = make_engine(settings.studio_db_path)
    migrate(engine)
    yield settings, session_factory(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _quiet_http_loggers():
    """Mirror setup_logging: httpx/httpcore INFO lines carry URLs."""
    names = ("httpx", "httpcore")
    old = {n: logging.getLogger(n).level for n in names}
    for n in names:
        logging.getLogger(n).setLevel(logging.WARNING)
    yield
    for n, lvl in old.items():
        logging.getLogger(n).setLevel(lvl)


def _metrics(sf, key: str) -> dict[date, SocialMetric]:
    with sf() as s:
        rows = s.scalars(select(SocialMetric).where(SocialMetric.account_key == key))
        return {r.metric_date: r for r in rows}


def _posts(sf) -> dict[str, SocialPost]:
    with sf() as s:
        return {r.external_id: r for r in s.scalars(select(SocialPost))}


def _by_key(results) -> dict[str, str]:
    return {r.key: r.status for r in results}


def test_nothing_connected_makes_no_request_and_writes_nothing(env):
    settings, sf = env
    with respx.mock(assert_all_called=False) as router:
        results = collect_all(settings, sf, NOW)
        assert not router.calls
    assert [(r.key, r.status) for r in results] == [
        ("bscode", "not_connected"),
        ("marca_uno", "not_connected"),
        ("marca_ia", "not_connected"),
        ("personal", "not_connected"),
        ("bscode_fb", "not_connected"),
    ]
    with sf() as s:
        assert s.scalars(select(SocialMetric)).first() is None


def test_instagram_rows_and_posts(env):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "ok"

    rows = _metrics(sf, "bscode")
    assert sorted(rows) == [D3, D2, D1]
    last = rows[D1]
    assert last.network == "instagram"
    assert (last.followers, last.media_count) == (42, 2)
    assert (last.reach, last.views, last.interactions) == (10, 25, 3)
    assert last.fetched_at == NOW
    assert (rows[D2].followers, rows[D2].media_count, rows[D2].reach) == (None, None, 10)

    posts = _posts(sf)
    reel = posts["m1"]
    assert (reel.account_key, reel.network) == ("bscode", "instagram")
    assert reel.permalink == "https://www.instagram.com/reel/abc/"
    assert reel.caption_short.startswith("Primer reel sobre SQL ")
    assert len(reel.caption_short) == 140
    assert reel.media_type == "REELS"
    assert reel.published_at == datetime(2026, 12, 20, 15, 0, tzinfo=UTC)
    assert (reel.reach, reel.views, reel.likes, reel.comments, reel.saves, reel.shares) == (
        100,
        150,
        5,
        2,
        1,
        3,
    )
    image = posts["m2"]
    assert image.media_type == "IMAGE" and image.caption_short is None
    assert image.saves == 0  # a real zero stays zero
    assert image.shares is None  # not delivered


def test_instagram_through_its_page_gives_the_same_rows(env):
    settings, sf = env
    fake = FakeInstagram(token="tok-page")
    # Page tokens do not expire and cannot be refreshed, however old they are.
    ig_token(
        settings.secrets_dir,
        "bscode",
        fake.token,
        fake.user_id,
        via_page=True,
        expires_at=None,
        refreshed_at=NOW - timedelta(days=200),
    )
    with respx.mock(assert_all_called=False) as router:
        mock_instagram_by_page(router, fake)
        results = collect_all(settings, sf, NOW)
    assert _by_key(results)["bscode"] == "ok"
    assert "refresh" not in fake.kinds()
    row = _metrics(sf, "bscode")[D1]
    assert (row.network, row.followers, row.reach, row.views) == ("instagram", 42, 10, 25)
    assert set(_posts(sf)) == {"m1", "m2"}


def test_each_day_is_asked_with_local_midnight_bounds(env):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
    asked = sorted(
        (int(p["since"]), int(p["until"])) for k, p in fake.calls if k == "account_insights"
    )
    midnight = int(datetime(2026, 12, 20, 6, 0, tzinfo=UTC).timestamp())
    assert asked == [(midnight + i * 86400, midnight + (i + 1) * 86400) for i in range(3)]
    params = next(p for k, p in fake.calls if k == "account_insights")
    assert params["metric_type"] == "total_value" and params["period"] == "day"


def test_running_twice_does_not_duplicate(env):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
        collect_all(settings, sf, NOW + timedelta(minutes=5))
    assert len(_metrics(sf, "bscode")) == 3
    assert len(_posts(sf)) == 2


def test_followers_keep_the_first_snapshot_and_insights_take_the_latest(env):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
        fake.profile["followers_count"] = 50
        fake.day_values["reach"] = 30
        collect_all(settings, sf, NOW + timedelta(hours=1))
        assert (_metrics(sf, "bscode")[D1].followers, _metrics(sf, "bscode")[D1].reach) == (42, 30)
        collect_all(settings, sf, NOW + timedelta(days=1))
    rows = _metrics(sf, "bscode")
    assert rows[date(2026, 12, 23)].followers == 50
    assert rows[D1].followers == 42


def test_what_meta_does_not_deliver_is_null(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.day_values = {}
    del fake.profile["followers_count"]
    fake.post_values = {}
    del fake.media[0]["like_count"]
    del fake.media[0]["comments_count"]
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "ok"
    rows = _metrics(sf, "bscode")
    assert sorted(rows) == [D1]  # older days only when Meta delivered something
    row = rows[D1]
    assert (row.followers, row.reach, row.views, row.interactions) == (None, None, None, None)
    reel = _posts(sf)["m1"]
    assert (reel.reach, reel.views, reel.likes, reel.comments, reel.saves) == (None,) * 5
    assert _posts(sf)["m2"].likes == 2  # falls back to like_count


def test_a_later_missing_value_keeps_the_stored_one(env):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
        fake.day_values = {}
        fake.post_values = {}
        collect_all(settings, sf, NOW + timedelta(hours=1))
    assert _metrics(sf, "bscode")[D1].reach == 10
    assert _posts(sf)["m1"].reach == 100


def test_a_rejected_metric_is_asked_alone_and_stays_null(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: (
        graph_error(100) if kind == "account_insights" and "views" in p["metric"] else None
    )
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "ok"
    row = _metrics(sf, "bscode")[D1]
    assert (row.reach, row.views, row.interactions) == (10, None, 3)


def test_media_list_without_caption_fields_on_error_100(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: (
        graph_error(100) if kind == "media" and "caption" in p["fields"] else None
    )
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "ok"
    assert len(_posts(sf)) == 2


def test_post_insights_retry_without_views(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: (
        graph_error(100) if kind == "post_insights" and "views" in p["metric"] else None
    )
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
    reel = _posts(sf)["m1"]
    assert (reel.reach, reel.views, reel.saves) == (100, None, 1)


def test_a_post_without_insights_keeps_what_the_list_gave(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: (
        graph_error(100) if kind == "post_insights" and p["media_id"] == "m1" else None
    )
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
    posts = _posts(sf)
    assert (posts["m1"].reach, posts["m1"].likes, posts["m1"].comments) == (None, 4, 1)
    assert posts["m2"].reach == 20
    assert fake.kinds().count("post_insights") == 3  # two tries for m1, one for m2


def test_posts_limit_is_sent(env):
    settings, sf = env
    settings.metrics_posts_limit = 7
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
    assert next(p for k, p in fake.calls if k == "media")["limit"] == "7"


def test_one_failing_account_does_not_stop_the_others(env):
    settings, sf = env
    broken = FakeInstagram("tok-a", "1")
    broken.reject = lambda kind, p: graph_error(2, 500) if kind == "me" else None
    good = FakeInstagram("tok-b", "2")
    good.post_values = {}
    good.media = []
    ig_token(settings.secrets_dir, "bscode", broken.token, broken.user_id)
    ig_token(settings.secrets_dir, "marca_uno", good.token, good.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, broken, good)
        results = _by_key(collect_all(settings, sf, NOW))
    assert results["bscode"] == "error"
    assert results["marca_uno"] == "ok"
    assert _metrics(sf, "bscode") == {}
    assert _metrics(sf, "marca_uno")[D1].followers == 42


def test_an_unexpected_answer_is_contained(env):
    settings, sf = env
    broken = FakeInstagram("tok-a", "1")
    broken.media = ["not a post"]  # type: ignore[list-item]
    good = FakeInstagram("tok-b", "2")
    good.media = []
    ig_token(settings.secrets_dir, "bscode", broken.token, broken.user_id)
    ig_token(settings.secrets_dir, "marca_uno", good.token, good.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, broken, good)
        results = _by_key(collect_all(settings, sf, NOW))
    assert results["marca_uno"] == "ok"
    assert results["bscode"] in ("ok", "partial", "error")


def test_posts_failure_keeps_the_account_row(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: graph_error(2, 500) if kind == "media" else None
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "partial"
    assert _metrics(sf, "bscode")[D1].followers == 42


def test_rate_limit_stops_the_posts_loop(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: graph_error(4) if kind == "post_insights" else None
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "partial"
    assert fake.kinds().count("post_insights") == 1


def test_revoked_token_is_marked_and_not_used_again(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: graph_error(190, 401)
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "reconnect"
        assert load_token(settings.secrets_dir, "bscode").revoked_at is not None
        calls = len(fake.calls)
        assert calls == 1
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "reconnect"
    assert len(fake.calls) == calls


def test_expired_token_asks_to_reconnect_without_requests(env):
    settings, sf = env
    ig_token(settings.secrets_dir, "bscode", "tok-ig", "1", expires_at=NOW - timedelta(seconds=1))
    with respx.mock(assert_all_called=False) as router:
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "reconnect"
        assert not router.calls


@pytest.mark.parametrize("age", [timedelta(days=7), None])
def test_old_token_is_refreshed_and_saved(env, age):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(
        settings.secrets_dir,
        "bscode",
        fake.token,
        fake.user_id,
        refreshed_at=NOW - age if age else None,
    )
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "ok"
    assert fake.kinds()[0] == "refresh"
    assert read_token_file(settings.secrets_dir, "bscode")["access_token"] == "tok-new"


def test_young_token_is_not_refreshed(env):
    settings, sf = env
    fake = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        collect_all(settings, sf, NOW)
    assert "refresh" not in fake.kinds()


def test_refresh_failure_still_collects(env):
    settings, sf = env
    fake = FakeInstagram()
    fake.reject = lambda kind, p: graph_error(2, 500) if kind == "refresh" else None
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id, refreshed_at=None)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode"] == "ok"
    assert read_token_file(settings.secrets_dir, "bscode")["access_token"] == fake.token


def test_only_restricts_the_accounts(env):
    settings, sf = env
    with respx.mock(assert_all_called=False):
        results = collect_all(settings, sf, NOW, only={"personal"})
    assert [r.key for r in results] == ["personal"]


def test_tokens_never_reach_logs_or_details(env, caplog):
    settings, sf = env
    fake = FakeInstagram("tok-very-secret")
    fake.reject = lambda kind, p: (
        graph_error(10, 403, "denied for tok-very-secret") if kind != "me" else None
    )
    ig_token(settings.secrets_dir, "bscode", fake.token, fake.user_id)
    with caplog.at_level(logging.DEBUG, logger="bscode_studio"):
        with respx.mock(assert_all_called=False) as router:
            mock_instagram(router, fake)
            results = collect_all(settings, sf, NOW)
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("bscode_studio"))
    assert "tok-very-secret" not in ours
    assert all("tok-very-secret" not in r.detail for r in results)
    assert _by_key(results)["bscode"] == "partial"


# --- Facebook -------------------------------------------------------------------------------


def test_facebook_page_rows_posts_and_reels(env):
    settings, sf = env
    fake = FakeFacebook()
    fb_token(settings.secrets_dir)
    with respx.mock(assert_all_called=False) as router:
        mock_facebook(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode_fb"] == "ok"

    rows = _metrics(sf, "bscode_fb")
    assert sorted(rows) == [D2, D1]  # nothing for D3, and nothing outside the window
    last = rows[D1]
    assert (last.network, last.followers, last.media_count) == ("facebook", 120, None)
    assert (last.reach, last.views, last.interactions) == (11, 30, 4)
    assert (rows[D2].followers, rows[D2].reach, rows[D2].interactions) == (None, 7, None)

    params = next(p for k, p in fake.calls if k == "page_insights")
    assert params["period"] == "day"
    assert int(params["since"]) == int(datetime(2026, 12, 20, 8, 0, tzinfo=UTC).timestamp())
    assert int(params["until"]) == int(NOW.timestamp())

    posts = _posts(sf)
    photo = posts["42_1"]
    assert (photo.network, photo.media_type) == ("facebook", "PHOTO")
    assert photo.caption_short == "Foto del taller"
    assert photo.published_at == datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    assert (photo.reach, photo.views, photo.likes, photo.comments, photo.shares, photo.saves) == (
        50,
        80,
        9,
        3,
        2,
        None,
    )
    reel = posts["555"]
    assert reel.media_type == "REELS"
    assert reel.permalink == "https://www.facebook.com/reel/555/"
    assert reel.published_at == datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    assert (reel.reach, reel.views, reel.likes, reel.comments, reel.shares, reel.saves) == (
        200,
        300,
        7,
        2,
        5,
        None,
    )


def test_facebook_without_page_insights_still_stores_followers(env):
    settings, sf = env
    fake = FakeFacebook()
    fake.reject = lambda kind, p: graph_error(100) if kind == "page_insights" else None
    fake.posts, fake.reels = [], []
    fb_token(settings.secrets_dir)
    with respx.mock(assert_all_called=False) as router:
        mock_facebook(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode_fb"] == "ok"
    rows = _metrics(sf, "bscode_fb")
    assert sorted(rows) == [D1]
    assert (rows[D1].followers, rows[D1].reach, rows[D1].views) == (120, None, None)


def test_facebook_reduced_fields_when_meta_refuses_the_full_ones(env):
    settings, sf = env
    fake = FakeFacebook()

    def reject(kind, p):
        if kind == "posts" and "reactions" in p["fields"]:
            return graph_error(200, 403)
        if kind == "reels" and "permalink_url" in p["fields"]:
            return graph_error(100)
        if kind == "reel_insights" and "post_impressions_unique" in p["metric"]:
            return graph_error(100)
        return None

    fake.reject = reject
    fake.posts = [
        {
            "id": "42_1",
            "message": "hola",
            "created_time": "2026-12-18T12:00:00+0000",
            "attachments": {"data": [{"media_type": "album"}]},
            "shares": {"count": 2},
        }
    ]
    fake.reels = [{"id": "555", "description": "r", "updated_time": "2026-12-22T12:00:00+0000"}]
    fb_token(settings.secrets_dir)
    with respx.mock(assert_all_called=False) as router:
        mock_facebook(router, fake)
        assert _by_key(collect_all(settings, sf, NOW))["bscode_fb"] == "ok"
    posts = _posts(sf)
    assert (posts["42_1"].likes, posts["42_1"].comments) == (None, None)
    # Only what other people write needs the extra permission.
    assert (posts["42_1"].media_type, posts["42_1"].shares) == ("ALBUM", 2)
    asked = [p["fields"] for k, p in fake.calls if k == "posts"]
    assert len(asked) == 2 and "attachments" in asked[1] and "comments" not in asked[1]
    reel = posts["555"]
    assert (reel.views, reel.reach, reel.published_at) == (300, None, None)


def test_facebook_failure_does_not_touch_instagram(env):
    settings, sf = env
    page = FakeFacebook()
    page.reject = lambda kind, p: graph_error(190, 401)
    account = FakeInstagram()
    ig_token(settings.secrets_dir, "bscode", account.token, account.user_id)
    fb_token(settings.secrets_dir)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, account)
        mock_facebook(router, page)
        results = _by_key(collect_all(settings, sf, NOW))
    assert (results["bscode"], results["bscode_fb"]) == ("ok", "reconnect")
    assert load_token(settings.secrets_dir, "bscode_fb").revoked_at is not None
