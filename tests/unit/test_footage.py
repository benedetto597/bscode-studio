"""Unit tests for external footage import, schema, pipeline routing, regenerate, and CLI."""

from __future__ import annotations

import copy
import json
import logging
from importlib import resources
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from typer.testing import CliRunner

from bscode_studio import cli
from bscode_studio.config import get_settings
from bscode_studio.db.models import Draft, Event, LocalIdea, PlatformText
from bscode_studio.domain.enums import DraftState, Platform
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metadata.build import build_caption, build_youtube, validate_field
from bscode_studio.pipeline import footage as footage_pipeline
from bscode_studio.pipeline import voice_job
from bscode_studio.pipeline.batch import duplicate_draft, regenerate
from bscode_studio.pipeline.footage import (
    build_footage_storyboard,
    import_footage_draft,
    split_script_into_beats,
)
from bscode_studio.pipeline.services import FOOTAGE, PREVIEW, STORYBOARD
from bscode_studio.render import footage as footage_render
from bscode_studio.render.engine import RenderPreset, render_storyboard
from bscode_studio.render.footage import FootageError, VideoInfo, probe_video, resolve_footage_path
from bscode_studio.storyboard.schema import (
    MAX_BEATS,
    MAX_ON_SCREEN_WORDS,
    MIN_BEATS,
    Storyboard,
    count_words,
    storyboard_json_schema,
)
from bscode_studio.voice.clean import AudioInfo
from bscode_studio.voice.transcribe import Word
from bscode_studio.web.app import create_app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_root_handlers():
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in before:
            root.removeHandler(h)
            h.close()


SAMPLE_SCRIPT = """\
Hoy te muestro cómo automatizar reportes en segundos desde tu teléfono.

Primero abres la aplicación y seleccionas el proyecto que quieres revisar.

Con un toque genera el resumen completo con gráficos claros y exportables.

Descarga la plantilla en el enlace y sígueme para más herramientas prácticas.
"""


def _load_manim_fixture() -> dict:
    text = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)


# --- Schema tests ------------------------------------------------------------


def test_existing_manim_storyboard_remains_valid_and_not_footage():
    sb = Storyboard.model_validate(_load_manim_fixture())
    assert sb.footage_path is None
    assert not sb.uses_footage


def test_footage_storyboard_schema_accepts_valid_and_rejects_bad_shapes():
    sb = build_footage_storyboard("Demo de producto", SAMPLE_SCRIPT)
    assert sb.uses_footage
    assert sb.footage_path == FOOTAGE
    assert all(b.kind == "footage" for b in sb.beats)
    # Round-trip JSON
    reloaded = Storyboard.model_validate_json(sb.model_dump_json())
    assert reloaded.uses_footage and len(reloaded.beats) == len(sb.beats)

    # Footage beat without footage_path is rejected
    data = sb.model_dump(mode="json")
    data["footage_path"] = None
    with pytest.raises(ValidationError, match="footage_path"):
        Storyboard.model_validate(data)

    # Mixing Manim beat inside footage storyboard is rejected
    mixed = sb.model_dump(mode="json")
    mixed["beats"][0]["kind"] = "title_card"
    mixed["beats"][0]["params"] = {"text": "Hola", "emphasis": []}
    with pytest.raises(ValidationError, match="kind 'footage'"):
        Storyboard.model_validate(mixed)

    # Path traversal in footage_path is rejected
    traversal = sb.model_dump(mode="json")
    traversal["footage_path"] = "../escape.mp4"
    with pytest.raises(ValidationError, match="\\.\\."):
        Storyboard.model_validate(traversal)

    # Absolute footage_path is rejected
    absolute = sb.model_dump(mode="json")
    absolute["footage_path"] = "/tmp/video.mp4"
    with pytest.raises(ValidationError, match="relative"):
        Storyboard.model_validate(absolute)

    # Existing Manim validation is untouched when footage_path is None
    bad_manim = copy.deepcopy(_load_manim_fixture())
    bad_manim["beats"][0]["kind"] = "footage"
    bad_manim["beats"][0]["params"] = {"path": "footage.mp4"}
    with pytest.raises(ValidationError, match="footage_path"):
        Storyboard.model_validate(bad_manim)


def test_llm_json_schema_omits_footage_extensions():
    schema = storyboard_json_schema()
    assert "footage_path" not in schema.get("properties", {})
    beat_enum = schema["$defs"]["Beat"]["properties"]["kind"]["enum"]
    assert "footage" not in beat_enum


# --- Script splitting & Storyboard building ----------------------------------


def test_split_script_by_blank_lines_and_merge_over_max_beats():
    chunks = split_script_into_beats(SAMPLE_SCRIPT)
    assert len(chunks) == 4

    many = "\n\n".join(f"Párrafo número {i} explicando una parte." for i in range(1, 13))
    merged = split_script_into_beats(many)
    assert len(merged) == MAX_BEATS
    assert "Párrafo número 1" in merged[0]
    assert "Párrafo número 12" in merged[-1]


def test_split_script_single_paragraph_splits_by_sentences():
    single = (
        "Primera oración del guion. Segunda oración con detalles! "
        "¿Tercera oración explicando el flujo? Cuarta oración con llamada a la acción. "
        "Quinta oración final."
    )
    chunks = split_script_into_beats(single)
    assert MIN_BEATS <= len(chunks) <= MAX_BEATS
    assert len(chunks) == 5


def test_split_script_short_and_empty_handling():
    short = split_script_into_beats("Solo una frase corta para demo rápida.")
    assert len(short) == 1

    with pytest.raises(FootageError, match="empty"):
        split_script_into_beats("   \n\n  ... ")


def test_build_footage_storyboard_respects_limits_and_metadata_builders():
    sb = build_footage_storyboard(
        "Demo de BSCode: búsqueda instantánea",
        SAMPLE_SCRIPT,
        content_line="productos",
        language="es",
        repo_url="https://github.com/benedetto597/demo",
    )
    assert MIN_BEATS <= len(sb.beats) <= MAX_BEATS
    assert all(count_words(b.on_screen_text) <= MAX_ON_SCREEN_WORDS for b in sb.beats)
    assert all(b.est_seconds >= 1.5 for b in sb.beats)
    assert set(sb.platform_texts) == set(Platform)
    assert "#shorts" in sb.platform_texts[Platform.youtube].hashtags
    assert "automatizar reportes" in sb.platform_texts[Platform.instagram].body_es

    for platform, text in sb.platform_texts.items():
        validate_field(platform, "hashtags", text.hashtags)
        if platform is Platform.youtube:
            yt = build_youtube(text, sb.repo_url or "", "@bscodedev", False, sb.keywords)
            validate_field(platform, "title", yt.title_es)
            validate_field(platform, "description", yt.description_es)
        else:
            cap = build_caption(platform, text, sb.repo_url or "", "@bscodedev", False)
            validate_field(platform, "caption", cap)


def test_build_footage_storyboard_truncates_very_long_script_and_supports_en():
    long_script = "\n\n".join(["Este es un guion muy largo de prueba. " * 25] * 4)
    sb = build_footage_storyboard("Long Product Demo", long_script, language="en")
    for platform in (Platform.instagram, Platform.facebook, Platform.tiktok):
        cap = build_caption(
            platform, sb.platform_texts[platform], "https://github.com/x", "@bscodedev", False
        )
        validate_field(platform, "caption", cap)
    assert "guion muy largo" in sb.platform_texts[Platform.instagram].body_en


# --- Probe validation (no ffmpeg required) -----------------------------------


def test_probe_video_rejects_missing_file(tmp_path: Path):
    with pytest.raises(FootageError, match="not found"):
        probe_video(tmp_path / "missing.mp4")


def test_probe_video_rejects_no_video_stream_and_duration_bounds(tmp_path: Path, monkeypatch):
    fake_file = tmp_path / "clip.mp4"
    fake_file.write_bytes(b"fake")

    # Audio-only file (no video stream)
    monkeypatch.setattr(
        footage_render,
        "run_ffmpeg",
        lambda args, **kw: json.dumps(
            {
                "streams": [{"codec_type": "audio", "codec_name": "aac"}],
                "format": {"duration": "10"},
            }
        ),
    )
    with pytest.raises(FootageError, match="no video stream"):
        probe_video(fake_file)

    # Attached album art is not treated as video stream
    monkeypatch.setattr(
        footage_render,
        "run_ffmpeg",
        lambda args, **kw: json.dumps(
            {
                "streams": [
                    {
                        "codec_type": "video",
                        "codec_name": "mjpeg",
                        "width": 500,
                        "height": 500,
                        "disposition": {"attached_pic": 1},
                    }
                ],
                "format": {"duration": "10"},
            }
        ),
    )
    with pytest.raises(FootageError, match="no video stream"):
        probe_video(fake_file)

    # Too short (< 5 s)
    monkeypatch.setattr(
        footage_render,
        "run_ffmpeg",
        lambda args, **kw: json.dumps(
            {
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280}
                ],
                "format": {"duration": "3.2"},
            }
        ),
    )
    with pytest.raises(FootageError, match="too short"):
        probe_video(fake_file)

    # Too long (> 180 s)
    monkeypatch.setattr(
        footage_render,
        "run_ffmpeg",
        lambda args, **kw: json.dumps(
            {
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280}
                ],
                "format": {"duration": "185.0"},
            }
        ),
    )
    with pytest.raises(FootageError, match="too long"):
        probe_video(fake_file)


# --- Import draft state, compose selection, regenerate, panel, CLI -----------


def _stub_footage_io(monkeypatch):
    monkeypatch.setattr(
        footage_pipeline,
        "probe_video",
        lambda p: (
            VideoInfo(duration=12.0, width=720, height=1280, codec="h264")
            if Path(p).is_file()
            else (_ for _ in ()).throw(FootageError(f"video file not found: {p}"))
        ),
    )

    def fake_norm(src, dst, brand, **kw):
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"normalized-mp4-bytes")
        return dst

    monkeypatch.setattr(footage_pipeline, "normalize_footage", fake_norm)


def test_import_draft_creates_awaiting_voice_draft_and_keeps_original(
    make_svc, tmp_path: Path, monkeypatch
):
    _stub_footage_io(monkeypatch)
    svc = make_svc()
    src_video = tmp_path / "recording.mov"
    original_bytes = b"original-phone-recording"
    src_video.write_bytes(original_bytes)
    script_file = tmp_path / "script.txt"
    script_file.write_text(SAMPLE_SCRIPT, encoding="utf-8")

    draft_id = import_footage_draft(
        svc,
        src_video,
        "Demo app móvil",
        script_file,
        content_line="productos",
        language="es",
        repo_url="https://github.com/benedetto597/demo",
    )

    # Original file is untouched
    assert src_video.is_file() and src_video.read_bytes() == original_bytes

    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert draft is not None
        assert draft.idea_source == "manual"
        assert draft.content_line == "productos"
        assert draft.state == DraftState.awaiting_voice
        assert draft.author_used == "footage"
        assert draft.audio_rights == "none"
        assert draft.repo_url == "https://github.com/benedetto597/demo"
        assert s.get(LocalIdea, draft.idea_id).status == "selected"
        rows = list(s.scalars(select(PlatformText).where(PlatformText.draft_id == draft_id)))
        assert {r.platform for r in rows} == set(Platform)
        events = list(s.scalars(select(Event).where(Event.draft_id == draft_id)))
        assert {"idea", "imported_footage"} <= {e.type for e in events}

    mdir = svc.media_dir(draft_id)
    assert (mdir / "footage_raw.mov").read_bytes() == original_bytes
    assert (mdir / FOOTAGE).read_bytes() == b"normalized-mp4-bytes"
    assert (mdir / PREVIEW).read_bytes() == b"normalized-mp4-bytes"
    assert (mdir / STORYBOARD).is_file()


def test_compose_path_selects_footage_without_calling_manim_or_authors(
    make_svc, tmp_path: Path, monkeypatch
):
    _stub_footage_io(monkeypatch)
    svc = make_svc()
    src_video = tmp_path / "rec.mp4"
    src_video.write_bytes(b"raw")
    script_file = tmp_path / "script.txt"
    script_file.write_text(SAMPLE_SCRIPT, encoding="utf-8")
    draft_id = import_footage_draft(svc, src_video, "Mi Producto", script_file)

    # Guard: neither LLM author nor Manim render may be invoked
    def fail_render(*a, **kw):
        raise AssertionError("svc.render must not be called for footage drafts")

    def fail_author(*a, **kw):
        raise AssertionError("svc.author must not be called for footage drafts")

    svc.render = fail_render
    svc.author.write_storyboard = fail_author
    svc.transcribe = lambda path: [
        Word("Hoy", 0.2, 0.6, 0.95),
        Word("te", 0.6, 0.9, 0.95),
        Word("muestro", 0.9, 1.5, 0.95),
        Word("primero", 2.0, 2.6, 0.95),
        Word("genera", 4.0, 4.6, 0.95),
        Word("descarga", 6.0, 6.8, 0.95),
    ]
    svc.thumbnail = lambda title, frame, out, brand, brand_dir, **kw: (
        Path(out).write_bytes(b"\x89PNG"),
        Path(out),
    )[1]

    composed_videos: list[Path] = []

    def fake_clean(src, dst):
        Path(dst).write_bytes(b"clean-wav")

    def fake_compose(video, voice, ass, out, **kw):
        composed_videos.append(Path(video))
        Path(out).write_bytes(b"final-mp4")
        return Path(out)

    def fake_grab(video, t, out):
        Path(out).write_bytes(b"\x89PNG")
        return Path(out)

    monkeypatch.setattr(voice_job, "clean_voice", fake_clean)
    monkeypatch.setattr(voice_job, "probe", lambda p: AudioInfo(8.0, "pcm_s16le", 48000, 1))
    monkeypatch.setattr(voice_job, "compose_final", fake_compose)
    monkeypatch.setattr(voice_job, "grab_frame", fake_grab)

    take = tmp_path / "take.wav"
    take.write_bytes(b"wav-bytes")
    voice_job.process_voice(svc, draft_id, take)

    expected_footage = resolve_footage_path(
        svc.media_dir(draft_id),
        Storyboard.model_validate_json(
            (svc.media_dir(draft_id) / STORYBOARD).read_text(encoding="utf-8")
        ),
    )
    assert composed_videos == [expected_footage]
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert draft.state == DraftState.ready_for_review
        assert draft.error is None


def test_regenerate_and_duplicate_on_footage_draft_never_call_authors(
    make_svc, tmp_path: Path, monkeypatch
):
    _stub_footage_io(monkeypatch)
    svc = make_svc()
    src_video = tmp_path / "rec.mp4"
    src_video.write_bytes(b"raw-video")
    script_file = tmp_path / "script.txt"
    script_file.write_text(SAMPLE_SCRIPT, encoding="utf-8")
    draft_id = import_footage_draft(svc, src_video, "Producto X", script_file)

    # Mark an edited platform text to verify regenerate preserves it
    with svc.session_factory() as s:
        row = s.get(PlatformText, (draft_id, Platform.instagram))
        row.body_es = "texto editado por Edgar"
        row.edited_by_user = True
        s.commit()

    def forbid_author(*a, **kw):
        raise AssertionError("LLM author must never be called for footage drafts")

    svc.author.write_storyboard = forbid_author
    svc.render = render_storyboard  # real render_storyboard copies footage without Manim

    # Remove preview to verify regenerate restores it
    mdir = svc.media_dir(draft_id)
    (mdir / PREVIEW).unlink()
    (mdir / "final.mp4").write_bytes(b"old-final")

    regenerate(svc, draft_id, "re-render please")

    assert (mdir / FOOTAGE).is_file()
    assert (mdir / "footage_raw.mp4").is_file()
    assert (mdir / PREVIEW).read_bytes() == b"normalized-mp4-bytes"
    assert not (mdir / "final.mp4").exists()
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert draft.state == DraftState.awaiting_voice
        assert (
            s.get(PlatformText, (draft_id, Platform.instagram)).body_es == "texto editado por Edgar"
        )

    # Duplicate also preserves footage and never calls authors
    from bscode_studio.pipeline.batch import author_existing

    new_id = duplicate_draft(svc, draft_id)
    author_existing(svc, new_id, "note")
    with svc.session_factory() as s:
        assert s.get(Draft, new_id).state == DraftState.awaiting_voice
    assert (svc.media_dir(new_id) / PREVIEW).read_bytes() == b"normalized-mp4-bytes"


def test_panel_shows_imported_footage_draft_under_por_grabar(make_svc, tmp_path: Path, monkeypatch):
    _stub_footage_io(monkeypatch)
    svc = make_svc()
    src_video = tmp_path / "rec.mp4"
    src_video.write_bytes(b"raw")
    script_file = tmp_path / "script.txt"
    script_file.write_text(SAMPLE_SCRIPT, encoding="utf-8")
    draft_id = import_footage_draft(svc, src_video, "Demo Panel", script_file)

    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)
    app = create_app(svc, queue)
    client = TestClient(app, base_url="http://127.0.0.1")

    home = client.get("/")
    assert home.status_code == 200
    assert "Demo Panel" in home.text
    assert "Por grabar" in home.text
    assert "Grabar voz" in home.text

    detail = client.get(f"/drafts/{draft_id}")
    assert detail.status_code == 200
    assert "Falta tu voz" in detail.text
    assert "preview.mp4" in detail.text
    assert "automatizar reportes" in detail.text


def test_cli_draft_help_and_import_command(tmp_path: Path, monkeypatch):
    help_res = runner.invoke(cli.app, ["draft", "--help"])
    assert help_res.exit_code == 0, help_res.output
    assert "import" in help_res.output

    _stub_footage_io(monkeypatch)
    monkeypatch.setenv("AUTHOR_ORDER", '["fake"]')
    get_settings.cache_clear()

    video = tmp_path / "screen.mp4"
    video.write_bytes(b"raw-screen")
    script = tmp_path / "script.txt"
    script.write_text(SAMPLE_SCRIPT, encoding="utf-8")

    res = runner.invoke(
        cli.app,
        [
            "draft",
            "import",
            "--video",
            str(video),
            "--title",
            "CLI Demo",
            "--script",
            str(script),
            "--content-line",
            "productos",
            "--language",
            "es",
            "--repo-url",
            "https://github.com/benedetto597/demo",
        ],
    )
    assert res.exit_code == 0, res.output
    draft_id = res.output.strip().splitlines()[-1]
    assert len(draft_id) == 36 and draft_id.count("-") == 4

    # Missing file fails with non-zero exit code
    bad = runner.invoke(
        cli.app,
        [
            "draft",
            "import",
            "--video",
            str(tmp_path / "nope.mp4"),
            "--title",
            "Bad",
            "--script",
            str(script),
        ],
    )
    assert bad.exit_code != 0
    assert "not found" in bad.output


def test_render_storyboard_copies_footage_without_manim(tmp_path: Path):
    sb = build_footage_storyboard("Direct render", SAMPLE_SCRIPT)
    mdir = tmp_path / "draft1"
    mdir.mkdir()
    (mdir / FOOTAGE).write_bytes(b"normalized-footage")
    out = render_storyboard(
        sb,
        [b.est_seconds for b in sb.beats],
        mdir / PREVIEW,
        RenderPreset.preview,
        {},
        tmp_path,
    )
    assert out == (mdir / PREVIEW).resolve()
    assert out.read_bytes() == b"normalized-footage"
