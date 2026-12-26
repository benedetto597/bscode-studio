"""A finished file takes the place of the old one even while the panel is sending it."""

from __future__ import annotations

from bscode_studio.files import put_in_place


def test_it_replaces_the_old_file_and_leaves_no_part(tmp_path):
    part, out = tmp_path / "v.part.mp4", tmp_path / "v.mp4"
    part.write_bytes(b"new")
    put_in_place(part, out)
    assert out.read_bytes() == b"new" and not part.exists()


def test_it_replaces_a_file_that_a_browser_is_still_downloading(tmp_path):
    """Windows refuses to rename over an open file (seen on 2026-12-26: a lost render)."""
    part, out = tmp_path / "v.part.mp4", tmp_path / "v.mp4"
    out.write_bytes(b"old and longer")
    part.write_bytes(b"new")
    with out.open("rb") as sending:
        sending.read(3)
        put_in_place(part, out)
    assert out.read_bytes() == b"new" and not part.exists()
