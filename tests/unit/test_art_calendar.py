"""When an art post goes out: rhythm, next free day and lateness."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bscode_studio.art.calendar import Rhythm, is_late, load_rhythm, next_free, save_rhythm

TZ = ZoneInfo("America/Tegucigalpa")


def local(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=TZ)


THURSDAY = local(2026, 12, 31, 12, 0)


def test_default_rhythm_is_three_evenings():
    assert Rhythm() == Rhythm(days=(6, 1, 3), time="19:00")


@pytest.mark.parametrize(
    ("now", "taken", "expected"),
    [
        (THURSDAY, set(), local(2026, 12, 31, 19, 0)),
        (local(2026, 12, 31, 18, 0), set(), local(2026, 12, 31, 19, 0)),  # exactly one hour
        (local(2026, 12, 31, 18, 30), set(), local(2027, 1, 3, 19, 0)),
        (THURSDAY, {date(2026, 12, 31), date(2027, 1, 3)}, local(2027, 1, 5, 19, 0)),
    ],
)
def test_next_free(now, taken, expected):
    found = next_free(now, taken, Rhythm(), TZ)
    assert found == expected
    assert found.utcoffset() == timedelta(0)


def test_next_free_reads_the_day_in_local_time():
    # 03:00 UTC of January 1st is still Thursday evening in Tegucigalpa
    now = datetime(2027, 1, 1, 3, 0, tzinfo=ZoneInfo("UTC"))
    assert next_free(now, set(), Rhythm(days=(4,), time="08:30"), TZ) == local(2027, 1, 1, 8, 30)


def test_a_full_month_still_finds_a_day():
    taken = {date(2026, 12, 31) + timedelta(days=i) for i in range(60)}
    found = next_free(THURSDAY, taken, Rhythm(), TZ).astimezone(TZ)
    assert found.date() not in taken and found.weekday() in (6, 1, 3)


def test_is_late():
    planned = local(2026, 12, 31, 19, 0)
    assert not is_late(planned, planned - timedelta(hours=1))
    assert not is_late(planned, planned + timedelta(hours=2, minutes=59))
    assert is_late(planned, planned + timedelta(hours=3, minutes=1))


def test_rhythm_without_days_is_refused():
    with pytest.raises(ValueError, match="Elige al menos un día"):
        Rhythm(days=())


@pytest.mark.parametrize("bad", [{"days": (7,)}, {"days": (-1,)}, {"time": "25:00"}, {"time": ""}])
def test_bad_rhythms_are_refused(bad):
    with pytest.raises(ValueError):
        Rhythm(**bad)


def test_rhythm_is_kept_per_account(tmp_path):
    assert load_rhythm(tmp_path, "marca_uno") == Rhythm()
    save_rhythm(tmp_path, "marca_uno", Rhythm(days=(0, 2), time="08:15"))
    save_rhythm(tmp_path, "marca_ia", Rhythm(days=(5,), time="20:00"))
    assert load_rhythm(tmp_path, "marca_uno") == Rhythm(days=(0, 2), time="08:15")
    assert load_rhythm(tmp_path, "marca_ia") == Rhythm(days=(5,), time="20:00")


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"marca_uno": 3}', '{"marca_uno": {"days": [], "time": "19:00"}}']
)
def test_a_damaged_file_gives_the_default(tmp_path, text):
    (tmp_path / "art_rhythm.json").write_text(text, encoding="utf-8")
    assert load_rhythm(tmp_path, "marca_uno") == Rhythm()
    save_rhythm(tmp_path, "marca_uno", Rhythm(days=(1,)))
    assert load_rhythm(tmp_path, "marca_uno") == Rhythm(days=(1,))
