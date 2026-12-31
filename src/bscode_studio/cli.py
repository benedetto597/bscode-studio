"""Typer CLI: batch, serve, idea add, draft render, auth youtube, doctor."""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from bscode_studio.authoring.base import Author
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.authoring.claude_code import ClaudeCodeAuthor
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.authoring.gemini import GeminiAuthor
from bscode_studio.authoring.rhythm import dull_points
from bscode_studio.brand import DEFAULT_BRAND_DIR, Brand, load_brand
from bscode_studio.config import ALL_INTERFACES, Settings, get_settings
from bscode_studio.db.session import make_engine, migrate, session_factory
from bscode_studio.domain.enums import Platform
from bscode_studio.examples.repo import ExamplesRepo
from bscode_studio.ideas.radar import RadarRepo
from bscode_studio.logging_setup import setup_logging
from bscode_studio.pipeline.services import Services
from bscode_studio.publish.base import Publisher, PublishError
from bscode_studio.publish.facebook import FacebookReelsPublisher
from bscode_studio.publish.instagram import InstagramReelsPublisher
from bscode_studio.publish.manual import ManualPublisher
from bscode_studio.publish.meta_auth import load_meta_token
from bscode_studio.publish.meta_graph import GraphClient
from bscode_studio.publish.tiktok import TikTokAuthError, TikTokInboxPublisher
from bscode_studio.publish.tiktok_auth import (
    TikTokToken,
    ensure_valid_tiktok_token,
    load_tiktok_token,
)
from bscode_studio.publish.youtube import YouTubePublisher
from bscode_studio.publish.youtube_auth import AuthMissing, load_youtube_service, run_youtube_auth
from bscode_studio.render.engine import RenderError, render_storyboard
from bscode_studio.render.html.probe import check_custom_fragment
from bscode_studio.thumbnail.render import render_thumbnail
from bscode_studio.visuals.gemini_cli import GeminiImages
from bscode_studio.visuals.hf_space import HuggingFaceSpaces
from bscode_studio.visuals.make import VisualMaker
from bscode_studio.world.make import WorldMaker

if TYPE_CHECKING:
    from bscode_studio.jobs.queue import JobQueue
from bscode_studio.world.stills import WorldPhotographer

log = logging.getLogger(__name__)

app = typer.Typer(help="BSCode Studio: short-video pipeline.", no_args_is_help=True)
idea_app = typer.Typer(help="Manage manual ideas.", no_args_is_help=True)
draft_app = typer.Typer(help="Draft utilities.", no_args_is_help=True)
auth_app = typer.Typer(help="Platform authorization.", no_args_is_help=True)
app.add_typer(idea_app, name="idea")
app.add_typer(draft_app, name="draft")
examples_app = typer.Typer(help="Public examples repo.", no_args_is_help=True)
metrics_app = typer.Typer(help="Daily social metrics.", no_args_is_help=True)
pin_app = typer.Typer(help="Panel PIN.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")
app.add_typer(examples_app, name="examples")
app.add_typer(metrics_app, name="metrics")
app.add_typer(pin_app, name="pin")

PUBLISHER_TICK_SECONDS = 60


def _utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass


@app.callback()
def _main(ctx: typer.Context) -> None:
    _utf8_stdout()
    if ctx.resilient_parsing or any(a in ("-h", "--help") for a in sys.argv[1:]):
        return
    setup_logging(get_settings())


def _session_factory(settings: Settings):
    engine = make_engine(settings.studio_db_path)
    migrate(engine)
    return session_factory(engine)


def _load_brand() -> Brand:
    path = DEFAULT_BRAND_DIR / "brand.toml"
    return load_brand(path) if path.is_file() else Brand()


def _build_author(settings: Settings, brand: Brand) -> Author:
    colors = brand.prompt_colors()
    authors: list[Author] = []
    for name in settings.author_order:
        if name == "claude":
            authors.append(ClaudeCodeAuthor(settings.claude_bin, brand_colors=colors))
        elif name == "gemini":
            key = settings.gemini_api_key
            if key is not None and key.get_secret_value() and settings.gemini_model:
                authors.append(
                    GeminiAuthor(key.get_secret_value(), settings.gemini_model, brand_colors=colors)
                )
        elif name == "fake":
            authors.append(FakeAuthor())
    if not authors:
        raise RuntimeError("no author configured: check AUTHOR_ORDER, GEMINI_API_KEY, GEMINI_MODEL")
    return ChainAuthor(authors, taste=dull_points)


def _meta_client_factory(settings: Settings):
    """Loads the Meta token on EACH call, so reconnecting from the panel needs no restart."""

    def factory():
        try:
            token = load_meta_token(settings.secrets_dir)
        except AuthMissing as exc:
            raise PublishError(
                "Meta no conectado: usa Conectar Meta en el panel", retryable=False
            ) from exc
        if token.revoked_at is not None:
            raise PublishError("Meta desconectado: reconecta Meta en el panel", retryable=False)
        return GraphClient(settings.meta_graph_version, token.page_token), token

    return factory


def _meta_token_or_none(settings: Settings):
    try:
        return load_meta_token(settings.secrets_dir)
    except AuthMissing:
        return None


def _meta_publisher(settings: Settings, platform: Platform) -> Publisher:
    flag, label, cls = (
        ("ENABLE_INSTAGRAM", "Instagram", InstagramReelsPublisher)
        if platform is Platform.instagram
        else ("ENABLE_FACEBOOK", "Facebook", FacebookReelsPublisher)
    )
    token = _meta_token_or_none(settings)
    if token is None:
        log.warning(
            "%s: %s=true pero Meta no está conectado; se usa el paquete manual", label, flag
        )
    elif token.revoked_at is not None:
        log.warning(
            "%s: %s=true pero el token de Meta está revocado (reconecta en el panel); "
            "se usa el paquete manual",
            label,
            flag,
        )
    elif platform is Platform.instagram and not token.ig_user_id:
        log.warning(
            "%s: %s=true pero Instagram Business no está vinculado a la Página; "
            "se usa el paquete manual",
            label,
            flag,
        )
    else:
        return cls(_meta_client_factory(settings))
    return ManualPublisher(platform)


def _tiktok_token_or_none(settings: Settings):
    try:
        return load_tiktok_token(settings.secrets_dir)
    except AuthMissing:
        return None


def _tiktok_token_provider(settings: Settings):
    """Loads/refreshes the TikTok token on EACH call, so reconnecting needs no restart."""

    def provider(force_refresh: bool = False, stale_access_token: str | None = None) -> TikTokToken:
        try:
            return ensure_valid_tiktok_token(
                settings,
                force_refresh=force_refresh,
                stale_access_token=stale_access_token,
            )
        except AuthMissing as exc:
            raise TikTokAuthError(str(exc), rejected=exc.rejected) from exc

    return provider


def _tiktok_publisher(settings: Settings) -> Publisher:
    token = _tiktok_token_or_none(settings)
    if token is None:
        log.warning(
            "TikTok: ENABLE_TIKTOK=true pero TikTok no está conectado; se usa el paquete manual"
        )
    elif token.revoked_at is not None:
        log.warning(
            "TikTok: ENABLE_TIKTOK=true pero el token de TikTok está revocado "
            "(reconecta en el panel); se usa el paquete manual"
        )
    else:
        direct = settings.tiktok_direct_post and "video.publish" in token.scope.split(",")
        if settings.tiktok_direct_post and not direct:
            log.warning(
                "TikTok: TIKTOK_DIRECT_POST=true pero el token no tiene video.publish "
                "(reconecta TikTok); se usa la bandeja"
            )
        return TikTokInboxPublisher(_tiktok_token_provider(settings), direct=direct)
    return ManualPublisher(Platform.tiktok)


def build_publisher(settings: Settings, platform: Platform) -> Publisher:
    """api or manual, from the flags and the tokens on disk right now."""
    if platform is Platform.youtube and settings.enable_youtube:
        return YouTubePublisher(lambda: load_youtube_service(settings.secrets_dir))
    if platform is Platform.instagram and settings.enable_instagram:
        return _meta_publisher(settings, platform)
    if platform is Platform.facebook and settings.enable_facebook:
        return _meta_publisher(settings, platform)
    if platform is Platform.tiktok and settings.enable_tiktok:
        return _tiktok_publisher(settings)
    return ManualPublisher(platform)


def _build_visual_maker(settings: Settings, brand: Brand) -> VisualMaker:
    token = settings.hf_token.get_secret_value() if settings.hf_token else None
    return VisualMaker(
        gemini=GeminiImages(settings.agy_bin, settings.agy_image_model),
        spaces=HuggingFaceSpaces(settings.hf_image_space, settings.hf_clip_space, token),
        brand=brand,
    )


def build_services(settings: Settings) -> Services:
    sf = _session_factory(settings)
    brand = _load_brand()
    # single source for the handle: an explicit HANDLE wins, otherwise brand/brand.toml
    settings.handle = settings.handle if "handle" in settings.model_fields_set else brand.handle
    brand = replace(brand, handle=settings.handle)
    publishers: dict[Platform, Publisher] = {p: build_publisher(settings, p) for p in Platform}
    return Services(
        settings=settings,
        session_factory=sf,
        author=_build_author(settings, brand),
        radar=RadarRepo(settings.radar_db_path),
        publishers=publishers,
        examples=ExamplesRepo(
            settings.examples_clone_dir,
            settings.examples_repo,
            settings.git_author_name,
            settings.git_author_email,
            gitleaks=settings.gitleaks_path,
        ),
        brand=brand,
        brand_dir=DEFAULT_BRAND_DIR,
        render=partial(render_storyboard, browsers_path=settings.playwright_browsers_path),
        thumbnail=partial(render_thumbnail, browsers_path=settings.playwright_browsers_path),
        probe_custom=partial(
            check_custom_fragment,
            brand_dir=DEFAULT_BRAND_DIR,
            browsers_path=settings.playwright_browsers_path,
        ),
        publisher_factory=partial(build_publisher, settings),
        visual_maker=_build_visual_maker(settings, brand),
        world_maker=WorldMaker(
            WorldPhotographer(DEFAULT_BRAND_DIR, settings.playwright_browsers_path)
        ),
    )


def _fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code)


def _collect_metrics_for_batch(settings: Settings, sf=None) -> None:
    """Run daily social metrics after the batch; failures are logged and never affect exit."""
    from bscode_studio.metrics import collect as metrics_collect

    engine = None
    try:
        if sf is None:
            engine = make_engine(settings.studio_db_path)
            migrate(engine)
            sf = session_factory(engine)
        results = metrics_collect.collect_all(settings, sf, datetime.now(UTC))
        for r in results:
            if r.status == "not_connected":
                continue
            if r.status == "ok":
                log.info("metrics %s (%s): ok", r.key, r.network)
            else:
                log.warning("metrics %s (%s): %s (%s)", r.key, r.network, r.status, r.detail)
    except Exception as exc:
        log.warning("metrics collection failed: %s", type(exc).__name__)
    finally:
        if engine is not None:
            engine.dispose()


@app.command()
def batch() -> None:
    """Run the nightly batch: pick ideas, author storyboards, render previews."""
    from bscode_studio.pipeline.batch import run_batch

    settings = get_settings()
    svc = None
    try:
        try:
            svc = build_services(settings)
        except Exception as exc:
            raise _fail(f"batch setup failed: {type(exc).__name__}: {exc}") from exc
        ids = run_batch(svc, datetime.now(UTC))
    finally:
        _collect_metrics_for_batch(settings, svc.session_factory if svc is not None else None)
    if not ids:
        typer.echo("no drafts created")
    for draft_id in ids:
        typer.echo(draft_id)


def _every(tick: Callable[[], None], stop: threading.Event, interval: float, name: str) -> None:
    """Call ``tick`` until ``stop``, in its own thread; a failure waits for the next turn."""

    def loop() -> None:
        while not stop.wait(interval):
            try:
                tick()
            except Exception:
                log.exception("%s tick failed", name)

    threading.Thread(target=loop, name=name, daemon=True).start()


def _start_art(svc: Services, queue: JobQueue, stop: threading.Event) -> None:
    """Prepare what a restart left halfway and publish art in its own thread: a slow upload
    never delays the rest of the studio."""
    from bscode_studio.art import posts, runner

    for post_id in runner.recover_art(svc):
        queue.submit("art", None, partial(posts.prepare_post, svc, post_id))
    _every(partial(runner.art_tick, svc), stop, PUBLISHER_TICK_SECONDS, "art-loop")


@app.command()
def serve(
    host: str = typer.Option(None, help="Bind host (default: settings)."),
    port: int = typer.Option(None, help="Bind port (default: settings)."),
) -> None:
    """Start the review panel, the job queue and the publisher loop."""
    settings = get_settings()
    bind = host or settings.bind_host
    if bind in ALL_INTERFACES and not settings.allow_all_interfaces:
        raise _fail(
            f"refusing to bind {bind!r}: it exposes the panel on every interface. "
            "Use 127.0.0.1 behind `tailscale serve`, or set ALLOW_ALL_INTERFACES=true.",
            code=2,
        )
    try:
        from bscode_studio.web.app import create_app
    except ImportError as exc:
        raise _fail(f"panel not available yet: {exc}") from exc

    import uvicorn

    from bscode_studio.jobs import publisher_loop
    from bscode_studio.jobs import queue as queue_mod

    svc = build_services(settings)
    queue = queue_mod.JobQueue(svc.session_factory, media_dir=settings.media_dir)
    queue.recover()
    publisher_loop.recover_publications(svc)
    queue.start()
    stop = threading.Event()
    _every(
        lambda: publisher_loop.publisher_tick(svc, datetime.now(UTC)),
        stop,
        PUBLISHER_TICK_SECONDS,
        "publisher-loop",
    )
    if settings.art_accounts:
        _start_art(svc, queue, stop)
    try:
        uvicorn.run(create_app(svc, queue), host=bind, port=port or settings.port)
    finally:
        stop.set()
        queue.stop()


@idea_app.command("add")
def idea_add(
    title: str = typer.Option(..., "--title", help="Idea title."),
    keywords: str = typer.Option("", "--keywords", help="Comma-separated keywords."),
    line: str = typer.Option("educacion", "--line", help="Content line."),
    lang: str = typer.Option("es", "--lang", help="Language."),
) -> None:
    """Add a manual idea to the studio DB."""
    from bscode_studio.ideas.local import add_local_idea

    sf = _session_factory(get_settings())
    kws = [k.strip() for k in keywords.split(",") if k.strip()]
    with sf() as session:
        idea = add_local_idea(session, title, kws, content_line=line, language=lang)
    typer.echo(idea.id)


@draft_app.command("render")
def draft_render(
    draft_id: str = typer.Argument(...),
    preset: str = typer.Option("preview", "--preset", help="preview or final."),
) -> None:
    """Render a draft's storyboard silently (est_seconds timings) for inspection."""
    from bscode_studio.db.models import Draft
    from bscode_studio.pipeline.batch import stored_scenes
    from bscode_studio.pipeline.services import load_storyboard

    if preset not in ("preview", "final"):
        raise _fail("--preset must be 'preview' or 'final'", code=2)
    svc = build_services(get_settings())
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None or not draft.storyboard_json:
            raise _fail(f"draft {draft_id} not found or has no storyboard")
        sb = load_storyboard(draft.storyboard_json)
    sb, codes = stored_scenes(svc, draft_id, sb)
    chosen = svc.preview_preset if preset == "preview" else svc.final_preset
    out = svc.media_dir(draft_id) / f"{preset}.mp4"
    svc.render(sb, [b.est_seconds for b in sb.beats], out, chosen, codes, svc.brand_dir)
    typer.echo(str(Path(out)))


@draft_app.command("rerender")
def draft_rerender(
    draft_id: str | None = typer.Argument(None, help="Draft id (omit with --all-open)."),
    all_open: bool = typer.Option(
        False, "--all-open", help="Every draft awaiting voice or in review."
    ),
) -> None:
    """Re-render drafts with the current engine from saved inputs (no LLM, no new voice).

    Approved, rejected and failed drafts are skipped."""
    from bscode_studio.pipeline.rerender import open_draft_ids, rerender_draft

    if (draft_id is None) != all_open:
        raise _fail("give one DRAFT_ID or --all-open", code=2)
    svc = build_services(get_settings())
    ids = open_draft_ids(svc) if all_open else [draft_id]
    failures = 0
    for i in ids:
        try:
            done = rerender_draft(svc, i)
        except LookupError as exc:
            raise _fail(str(exc)) from None
        except Exception as exc:  # keep going: one broken draft must not stop the rest
            failures += 1
            done = f"error: {exc}"
        typer.echo(f"{i} {done}")
    if failures:
        raise typer.Exit(1)


@draft_app.command("import")
def draft_import(
    video: Annotated[Path, typer.Option("--video", help="Path to source video file.")],
    title: Annotated[str, typer.Option("--title", help="Draft title.")],
    script: Annotated[Path, typer.Option("--script", help="Path to script text file.")],
    content_line: Annotated[str, typer.Option("--content-line", help="Content line.")] = (
        "productos"
    ),
    language: Annotated[str, typer.Option("--language", help="Script language (e.g. es, en).")] = (
        "es"
    ),
    repo_url: Annotated[
        str | None, typer.Option("--repo-url", help="Optional repository or product URL.")
    ] = None,
) -> None:
    """Import an external video and script as a draft awaiting voice."""
    from bscode_studio.pipeline.footage import import_footage_draft
    from bscode_studio.render.footage import FootageError
    from bscode_studio.voice.clean import FFmpegError

    svc = build_services(get_settings())
    try:
        draft_id = import_footage_draft(
            svc,
            video,
            title,
            script,
            content_line=content_line,
            language=language,
            repo_url=repo_url,
        )
    except (FootageError, FFmpegError) as exc:
        raise _fail(f"import failed: {exc}") from exc
    typer.echo(draft_id)


@draft_app.command("lyrics")
def draft_lyrics(
    artist: Annotated[str, typer.Option("--artist", help="Song artist.")],
    title: Annotated[str, typer.Option("--title", help="Song title.")],
    start: Annotated[
        str | None, typer.Option("--from", help="Fragment start (m:ss); default: the chorus.")
    ] = None,
    end: Annotated[str | None, typer.Option("--to", help="Fragment end (m:ss).")] = None,
    style: Annotated[str, typer.Option("--style", help="auto | sql | editor")] = "auto",
    language: Annotated[str, typer.Option("--language", help="Caption language: es | en")] = ("es"),
    lrc: Annotated[
        Path | None, typer.Option("--lrc", help="Local .lrc file instead of LRCLIB.")
    ] = None,
) -> None:
    """Create a lyrics-as-code draft (silent video; the song is added in each app)."""
    from bscode_studio.lyrics.source import LyricsError
    from bscode_studio.pipeline.lyrics import LyricsRequest, import_lyrics

    svc = build_services(get_settings())
    req = LyricsRequest(
        artist=artist,
        title=title,
        start=start,
        end=end,
        style=style,
        language=language,
        lrc_path=str(lrc.resolve()) if lrc else None,
    )
    try:
        draft_id = import_lyrics(svc, req)
    except (LyricsError, RenderError, ValueError, RuntimeError) as exc:
        raise _fail(f"lyrics failed: {exc}") from exc
    typer.echo(draft_id)


@draft_app.command("terminal")
def draft_terminal(
    reference: Annotated[str, typer.Argument(help="Image, GIF or video file, or an https link.")],
    subject: Annotated[str, typer.Option("--subject", help="What it shows (optional).")] = "",
    start: Annotated[
        str, typer.Option("--from", help="Moment of the video (m:ss); default: best loop.")
    ] = "",
    sound: Annotated[
        str, typer.Option("--sound", help="reference | none | an audio file | a song link")
    ] = "reference",
    sound_start: Annotated[str, typer.Option("--sound-from", help="Sound start (m:ss).")] = "",
) -> None:
    """Create a terminal-art loop from a visual reference, left in review."""
    import shutil
    import tempfile

    from bscode_studio.pipeline import terminal
    from bscode_studio.terminal_art.spec import TerminalArtError

    svc = build_services(get_settings())
    is_link = "://" in reference
    with tempfile.TemporaryDirectory(prefix="terminal-art-") as tmp:

        def copy(path: str, name: str) -> Path:  # the draft takes ownership of its files
            if not Path(path).is_file():
                raise _fail(f"file not found: {path}")
            return Path(shutil.copy2(path, Path(tmp) / f"{name}{Path(path).suffix}"))

        if sound in ("reference", "none"):
            choice = terminal.SoundChoice(sound=sound, start=sound_start)
        elif "://" in sound:
            choice = terminal.SoundChoice(sound="link", link=sound, start=sound_start)
        else:
            choice = terminal.SoundChoice(
                sound="file", file=copy(sound, "sound"), start=sound_start
            )
        try:
            draft_id = terminal.create_terminal_draft(
                svc,
                subject=subject,
                link=reference if is_link else "",
                file=None if is_link else copy(reference, "visual"),
                start=start,
                sound=choice,
            )
            terminal.build_terminal_draft(svc, draft_id)
        except (TerminalArtError, RenderError, ValueError, RuntimeError) as exc:
            raise _fail(f"terminal art failed: {exc}") from exc
    typer.echo(draft_id)


@auth_app.command("youtube")
def auth_youtube() -> None:
    """Authorize the YouTube channel (opens a browser once)."""
    try:
        run_youtube_auth(get_settings().secrets_dir)
    except AuthMissing as exc:
        raise _fail(str(exc)) from exc
    typer.echo("YouTube authorized.")


@auth_app.command("youtube-metrics")
def auth_youtube_metrics() -> None:
    """Authorize read-only YouTube Analytics for the channel (opens a browser once)."""
    try:
        run_youtube_auth(get_settings().secrets_dir, metrics=True)
    except AuthMissing as exc:
        raise _fail(str(exc)) from exc
    typer.echo("YouTube Analytics authorized (read-only).")


@examples_app.command("sync")
def examples_sync() -> None:
    """Sync repo metadata and the index README of the examples repo."""
    from bscode_studio.examples.repo import ExamplePublishError

    svc = build_services(get_settings())
    try:
        svc.examples.ensure()
        sha = svc.examples.sync_index()
    except ExamplePublishError as exc:
        raise _fail(str(exc)) from exc
    if sha is None:
        typer.echo("index already up to date")
    else:
        typer.echo(f"https://github.com/{get_settings().examples_repo}/commit/{sha}")


@metrics_app.command("collect")
def metrics_collect_cmd(
    account: Annotated[
        list[str] | None,
        typer.Option("--account", help="Limit collection to specific account key(s)."),
    ] = None,
) -> None:
    """Collect daily Instagram, Facebook and YouTube metrics into studio.db."""
    from bscode_studio.metrics import collect as metrics_collect
    from bscode_studio.metrics.accounts import readable

    settings = get_settings()
    only: set[str] | None = None
    if account:
        known = {a.key for a in readable(settings)}
        unknown = [k for k in account if k not in known]
        if unknown:
            raise _fail(f"unknown account: {', '.join(unknown)}", code=2)
        only = set(account)
    engine = make_engine(settings.studio_db_path)
    migrate(engine)
    try:
        results = metrics_collect.collect_all(
            settings, session_factory(engine), datetime.now(UTC), only=only
        )
    finally:
        engine.dispose()
    for r in results:
        suffix = f" {r.detail}" if r.detail else ""
        typer.echo(f"{r.key} {r.network} {r.status}{suffix}")
    if any(r.status in ("error", "partial", "reconnect") for r in results):
        raise typer.Exit(1)


@pin_app.command("set")
def pin_set() -> None:
    """Set or replace the panel PIN (closes every open device)."""
    from bscode_studio.web.pin import set_pin

    value = typer.prompt(
        "PIN nuevo (6 a 64 caracteres)",
        hide_input=True,
        confirmation_prompt="Repite el PIN",
    )
    try:
        set_pin(get_settings().secrets_dir, value)
    except ValueError as exc:
        raise _fail(str(exc)) from None
    typer.echo("PIN guardado. Se cerraron las sesiones abiertas en otros dispositivos.")


@pin_app.command("clear")
def pin_clear() -> None:
    """Remove the panel PIN (any device on the tailnet will be able to publish)."""
    from bscode_studio.web.pin import clear_pin

    if not typer.confirm("¿Quitar el PIN del panel?", default=False):
        typer.echo("Sin cambios.")
        return
    if clear_pin(get_settings().secrets_dir):
        typer.echo("PIN eliminado.")
    else:
        typer.echo("No había ningún PIN configurado.")


@app.command()
def doctor() -> None:
    """Check the local environment."""
    from bscode_studio.doctor import run_checks

    checks = run_checks(get_settings())
    for c in checks:
        mark = "✔" if c.ok else "✖"
        suffix = "" if c.ok or c.required else " (warning)"
        typer.echo(f"{mark} {c.name}: {c.detail}{suffix}")
    if any(not c.ok and c.required for c in checks):
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
