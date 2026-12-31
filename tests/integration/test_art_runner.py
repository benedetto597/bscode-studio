"""Approved art posts go out by themselves: on time, once, and without asking for help."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, update

from bscode_studio.art import posts, runner
from bscode_studio.art.accounts import ArtNotConnected
from bscode_studio.art.intake import add_asset, create_batch
from bscode_studio.db.models import ArtPost, ArtPublication, Publication
from bscode_studio.domain.enums import ArtState, Platform, PubStatus
from bscode_studio.jobs.publisher_loop import publisher_tick
from bscode_studio.publish.base import PublishError
from tests.art_meta import START, TOKEN, Clock, FakeMeta
from tests.art_support import clip, texture

pytestmark = pytest.mark.render
TZ = ZoneInfo("America/Tegucigalpa")
IG, FB = Platform.instagram, Platform.facebook


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def meta(clock) -> FakeMeta:
    return FakeMeta(clock)


@pytest.fixture
def svc(make_svc, clock):
    return make_svc(clock=clock.now)


@pytest.fixture
def tick(svc, meta, clock):
    def run(connect=lambda settings, key: (meta.client(), TOKEN)) -> None:
        runner.art_tick(svc, connect=connect, sleep=clock.sleep)

    return run


@pytest.fixture
def approved(svc, tmp_path):
    """An approved post of photos (or the given files) for ``when``."""
    seeds = iter(range(100))
    batches: list[str] = []

    def make(when: datetime | None, count=1, extra=(), networks=(IG, FB)) -> str:
        batches[:] = batches or [create_batch(svc, "marca_uno")]
        files = list(extra)
        for _ in range(count):
            files.insert(0, tmp_path / f"p{next(seeds)}.jpg")
            texture(next(seeds)).save(files[0])
        assets = [add_asset(svc, batches[0], f) for f in files]
        post_id = posts.create_post(svc, batches[0], assets)
        for asset in assets[count:]:
            posts.set_piece(svc, post_id, asset, crop=False, facebook_reel=len(assets) > 1)
        posts.prepare_post(svc, post_id)
        posts.set_text(svc, post_id, f"Retrato {post_id[:4]}", ["acuarela"], {assets[0]: "alt"})
        posts.set_plan(svc, post_id, when, list(networks))
        posts.approve_post(svc, post_id)
        return post_id

    return make


def rows(svc, post_id: str) -> dict[tuple[Platform, str], ArtPublication]:
    with svc.session_factory() as session:
        found = session.scalars(select(ArtPublication).where(ArtPublication.post_id == post_id))
        return {(r.network, "main" if r.part == "main" else "reel"): r for r in found}


def row(svc, post_id: str, network=IG) -> ArtPublication:
    return rows(svc, post_id)[network, "main"]


SOON = START + timedelta(hours=1)


def test_nothing_goes_out_before_its_time_or_without_approval(svc, meta, clock, tick, approved):
    waiting, removed = approved(SOON), approved(SOON)
    posts.unapprove_post(svc, removed)
    clock.advance(minutes=59)
    tick()
    assert meta.calls == [] and row(svc, waiting).status is PubStatus.pending
    clock.advance(minutes=1)
    tick()
    assert len(meta.media) == len(meta.feed) == 1


def test_due_post_goes_out_on_both_networks(svc, meta, clock, tick, approved):
    post_id = approved(SOON, count=2)
    clock.advance(hours=1)
    tick()
    text = f"Retrato {post_id[:4]}\n\n#acuarela"
    assert meta.media[0]["caption"] == meta.feed[0]["message"] == text
    folder = posts.post_dir(svc, _post(svc, post_id))
    sent = [(folder / n).read_bytes() for n in ("01.jpg", "02.jpg")]
    assert meta.feed[0]["photos"] == sent
    assert meta.sent("POST", "IG1/media")[0]["alt_text"] == "alt"
    for network, public in ((IG, meta.media[0]), (FB, meta.feed[0])):
        done = row(svc, post_id, network)
        assert (done.status, done.external_id) == (PubStatus.published, public["id"])
        assert done.url and done.published_at and done.last_error is None
    before = len(meta.calls)
    clock.advance(days=3)
    tick()
    assert len(meta.calls) == before


def _post(svc, post_id: str) -> ArtPost:
    with svc.session_factory() as session:
        return session.get(ArtPost, post_id)


def test_each_part_gets_its_own_files(svc, meta, clock, tick, approved, tmp_path):
    mixed = approved(SOON, count=1, extra=[clip(tmp_path / "v.mp4", 4)])
    folder = posts.post_dir(svc, _post(svc, mixed))
    clock.advance(hours=1)
    tick()
    assert {k: r.status for k, r in rows(svc, mixed).items()} == {
        (IG, "main"): PubStatus.published,
        (FB, "main"): PubStatus.published,
        (FB, "reel"): PubStatus.published,
    }
    parent = meta.sent("POST", "IG1/media")[-1]
    children = [meta.containers[c] for c in parent["children"].split(",")]
    assert [c.get("photo") or c["bytes"] for c in children] == [
        (folder / "01.jpg").read_bytes(),
        (folder / "02.mp4").read_bytes(),
    ]
    assert meta.feed[0]["photos"] == [(folder / "01.jpg").read_bytes()]
    (reel,) = meta.published_reels()
    assert reel["bytes"] == (folder / "02-reel.mp4").read_bytes()


def test_a_reel_uses_its_cover_and_keeps_notices(svc, meta, clock, tick, approved, tmp_path):
    post_id = approved(None, count=0, extra=[clip(tmp_path / "v.mp4", 5)])
    posts.set_video(svc, post_id, start=None, end=None, cover=3)
    posts.prepare_post(svc, post_id)
    posts.approve_post(svc, post_id)
    meta.matches = True
    clock.t = row(svc, post_id).scheduled_at
    tick()
    assert meta.sent("POST", "IG1/media")[0]["thumb_offset"] == "3000"
    assert "derechos" in row(svc, post_id).notice and "derechos" in row(svc, post_id, FB).notice


def test_one_network_failing_does_not_stop_the_other(svc, meta, clock, tick, approved):
    post_id = approved(SOON)
    clock.advance(hours=1)
    meta.cut_on("POST", "IG1/media", "before")
    tick()
    failed, fine = row(svc, post_id), row(svc, post_id, FB)
    assert (failed.status, failed.attempts) == (PubStatus.pending, 1) and failed.last_error
    assert fine.status is PubStatus.published
    clock.advance(minutes=1)
    tick()
    assert row(svc, post_id).status is PubStatus.published
    assert len(meta.media) == len(meta.feed) == 1


def test_two_ticks_at_once_publish_once(svc, meta, clock, approved):
    post_id = approved(SOON, count=2)
    clock.advance(hours=1)
    gate = threading.Barrier(2)

    def run() -> None:
        gate.wait()
        runner.art_tick(svc, connect=lambda s, k: (meta.client(), TOKEN), sleep=clock.sleep)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(meta.media) == len(meta.feed) == 1
    assert row(svc, post_id).status is row(svc, post_id, FB).status is PubStatus.published


def test_transient_errors_wait_longer_each_time(svc, clock, tick, approved):
    post_id = approved(SOON, networks=[IG])
    clock.advance(hours=1)
    tries = []

    def down(settings, key):
        tries.append(clock.now())
        raise PublishError("Error de red", retryable=True)

    for _ in range(3000):
        tick(down)
        if row(svc, post_id).status is PubStatus.failed:
            break
        clock.advance(minutes=1)
    waits = [round((b - a).total_seconds()) for a, b in zip(tries, tries[1:], strict=False)]
    assert waits == list(runner.BACKOFF_SECONDS) == [60, 600, 3600, 10800, 21600, 43200]
    done = row(svc, post_id)
    assert done.last_error == "Error de red" and _post(svc, post_id).moved_from is None


def test_a_refusal_is_told_soon(svc, clock, tick, approved):
    post_id = approved(SOON, networks=[IG])
    clock.advance(hours=1)

    def refused(settings, key):
        raise PublishError("Meta (código 100): no", retryable=False)

    for minutes in (0, 1, 10):
        clock.advance(minutes=minutes)
        assert row(svc, post_id).status is PubStatus.pending
        tick(refused)
    assert row(svc, post_id).status is PubStatus.failed and row(svc, post_id).attempts == 3


def test_retry_goes_out_now(svc, meta, clock, tick, approved):
    post_id = approved(SOON, networks=[IG])
    with svc.session_factory() as session:
        session.execute(
            update(ArtPublication).values(status=PubStatus.failed, attempts=7, last_error="x")
        )
        session.commit()
    clock.advance(days=2)
    runner.retry_art(svc, row(svc, post_id).id)
    again = row(svc, post_id)
    assert (again.status, again.attempts, again.last_error) == (PubStatus.pending, 0, None)
    tick()
    assert row(svc, post_id).status is PubStatus.published and len(meta.media) == 1
    with pytest.raises(LookupError):
        runner.retry_art(svc, row(svc, post_id).id)  # it is already public
    assert row(svc, post_id).status is PubStatus.published


@pytest.mark.parametrize("known", [True, False])
def test_lost_permission_waits_and_then_goes_out(svc, meta, clock, tick, approved, known):
    post_id = approved(SOON)
    clock.advance(hours=1)
    revoked = []
    if known:

        def connect(settings, key):
            raise ArtNotConnected("«marca_uno» no tiene permiso para publicar")

        tick(connect)
        tick(connect)
    else:
        meta.token_ok = False
        real = runner.mark_art_revoked
        runner.mark_art_revoked = lambda folder, key, now, **kw: revoked.append((key, kw))
        try:
            tick()
        finally:
            runner.mark_art_revoked = real
        assert revoked and revoked[0][0] == "marca_uno" and revoked[0][1]["rejected"]
    for network in (IG, FB):
        waiting = row(svc, post_id, network)
        assert (waiting.status, waiting.attempts) == (PubStatus.pending, 0) and waiting.last_error
    meta.token_ok = True
    clock.advance(minutes=30)
    tick()
    assert len(meta.media) == len(meta.feed) == 1


def test_a_long_time_off_spreads_the_late_posts(svc, meta, clock, tick, approved):
    ids = [approved(SOON + timedelta(minutes=m)) for m in (2, 1, 0)]  # all on the same evening
    busy = approved(datetime(2027, 1, 5, 9, 0, tzinfo=TZ))  # Tuesday, by hand
    planned = {i: row(svc, i).scheduled_at for i in ids}
    clock.advance(hours=11)
    tick()
    assert meta.calls == []
    days = [row(svc, i).scheduled_at.astimezone(TZ) for i in reversed(ids)]
    # the first one keeps being the first; Tuesday is taken
    assert days == [datetime(2027, 1, d, 19, 0, tzinfo=TZ) for d in (7, 10, 12)]
    for i in ids:
        assert row(svc, i).scheduled_at == row(svc, i, FB).scheduled_at
        assert _post(svc, i).moved_from == planned[i]
    assert _post(svc, busy).moved_from is None
    clock.t = days[0].astimezone(UTC)
    tick()
    assert row(svc, ids[2]).status is PubStatus.published
    posts.set_plan(svc, ids[1], None, [IG, FB])
    posts.approve_post(svc, ids[1])
    assert _post(svc, ids[1]).moved_from is None  # a new date is not a moved one


def test_posts_without_permission_do_not_pile_up(svc, meta, clock, tick, approved):
    """Weeks without permission: they keep their turns instead of going out all together."""
    ids = [approved(SOON), approved(SOON + timedelta(minutes=1))]

    def connect(settings, key):
        raise ArtNotConnected("«marca_uno» no tiene permiso para publicar")

    for _ in range(40):
        clock.advance(hours=12)
        tick(connect)
    tick()
    assert len(meta.media) <= 1
    dates = {row(svc, i).scheduled_at.date() for i in ids}
    assert len(dates) == 2


def test_a_little_late_goes_out_now(svc, meta, clock, tick, approved):
    approved(SOON)
    clock.advance(hours=3, minutes=59)
    tick()
    assert len(meta.media) == 1


def test_late_but_already_started_finishes_now(svc, meta, clock, tick, approved):
    post_id = approved(SOON)
    clock.advance(hours=1)
    meta.cut_on("POST", "P1/feed", "before")
    tick()
    assert row(svc, post_id).status is PubStatus.published
    clock.advance(hours=20)
    tick()
    assert row(svc, post_id, FB).status is PubStatus.published and len(meta.feed) == 1
    assert _post(svc, post_id).moved_from is None


def test_restart_in_the_middle_resumes_from_the_checkpoint(svc, meta, clock, tick, approved):
    post_id = approved(SOON, count=2, networks=[IG])
    clock.advance(hours=1)

    meta.cut_on("POST", "media_publish", "after")
    tick()  # published, but nobody knows
    with svc.session_factory() as session:
        session.execute(update(ArtPublication).values(status=PubStatus.publishing))
        session.commit()
    tick()
    assert row(svc, post_id).status is PubStatus.publishing  # still someone else's
    assert runner.recover_art(svc) == []
    tick()
    assert row(svc, post_id).status is PubStatus.published and len(meta.media) == 1


def test_recover_returns_what_was_left_to_prepare(svc, approved, tmp_path):
    done = approved(SOON)
    with svc.session_factory() as session:
        batch = session.get(ArtPost, done).batch_id
    ids = {}
    for state in ArtState:
        path = tmp_path / "x.jpg"
        texture(50 + len(ids)).save(path)
        ids[state] = posts.create_post(svc, batch, [add_asset(svc, batch, path)])
        with svc.session_factory() as session:
            session.execute(update(ArtPost).where(ArtPost.id == ids[state]).values(state=state))
            session.commit()
    assert set(runner.recover_art(svc)) == {ids[ArtState.draft], ids[ArtState.preparing]}


def test_taking_the_approval_away_stops_what_has_not_been_sent(svc, meta, clock, tick, approved):
    """The user changes the post between two attempts, while another one holds the row."""
    post_id = approved(SOON, networks=[IG])
    clock.advance(hours=1)

    def connect(settings, key):
        with svc.session_factory() as session:  # what an edit does in the panel
            session.execute(ArtPublication.__table__.delete())
            session.commit()
        return meta.client(), TOKEN

    tick(connect)
    assert meta.media == [] and rows(svc, post_id) == {}


def test_missing_copies_are_told(svc, meta, clock, tick, approved):
    post_id = approved(SOON, networks=[IG])
    (posts.post_dir(svc, _post(svc, post_id)) / "01.jpg").unlink()
    clock.advance(hours=1)
    tick()
    assert "01.jpg" not in row(svc, post_id).last_error and "copia" in row(svc, post_id).last_error
    assert meta.calls == []


def test_unexpected_errors_never_leave_it_stuck(svc, clock, tick, approved):
    post_id = approved(SOON, networks=[IG])
    clock.advance(hours=1)

    def broken(settings, key):
        raise RuntimeError("token=secreto")

    tick(broken)
    waiting = row(svc, post_id)
    assert (waiting.status, waiting.attempts) == (PubStatus.pending, 1)
    assert "secreto" not in waiting.last_error


def test_bscode_publications_are_untouched(svc, meta, clock, tick, approved):
    post_id = approved(SOON)
    clock.advance(hours=1)
    publisher_tick(svc, clock.now())
    assert row(svc, post_id).status is PubStatus.pending
    tick()
    with svc.session_factory() as session:
        assert session.scalars(select(Publication)).all() == []
