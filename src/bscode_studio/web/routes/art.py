"""Art section: upload a batch, build posts with its pieces, review them and approve them."""

from __future__ import annotations

import io
import json
import math
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from PIL import Image
from sqlalchemy import select
from starlette.datastructures import FormData, UploadFile

from bscode_studio.art import batches, plans, posts, runner, write
from bscode_studio.art.build import expected_copies, load_pieces, needs_song, post_dir
from bscode_studio.art.calendar import Rhythm, save_rhythm
from bscode_studio.art.framing import Framing, Scene, Spot, scene_from_dict
from bscode_studio.art.intake import (
    MAX_VIDEO_BYTES,
    ArtError,
    add_asset,
    batch_assets,
    create_batch,
    thumbnail,
)
from bscode_studio.art.propose import Kind
from bscode_studio.db.models import (
    ArtAsset,
    ArtBatch,
    ArtPlan,
    ArtPost,
    ArtPostItem,
    ArtPublication,
)
from bscode_studio.domain.enums import ArtState
from bscode_studio.lyrics.fragment import parse_clock
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.web import art_proposals_view, art_view
from bscode_studio.web.common import flash, parse_local, queue_of, render, svc_of, tz_of
from bscode_studio.web.routes.terminal import SOUND_EXTS, form_text, save_upload

router = APIRouter(prefix="/art")

MAX_BODY = MAX_VIDEO_BYTES + 1024 * 1024
TOO_BIG = "El archivo pesa más de 300 MB"
APPROVED = "Ya está aprobada: toca «Cambiar» para editarla"
THUMB_CACHE = "private, max-age=31536000, immutable"


# --- what the address names --------------------------------------------------------------


def _account(request: Request, key: str) -> str:
    if key not in svc_of(request).settings.art_accounts:
        raise HTTPException(404)
    return key


def _batch(request: Request, batch_id: str) -> ArtBatch:
    with svc_of(request).session_factory() as session:
        batch = session.get(ArtBatch, batch_id)
    if batch is None:
        raise HTTPException(404)
    _account(request, batch.account_key)
    return batch


def _post(request: Request, post_id: str) -> ArtPost:
    with svc_of(request).session_factory() as session:
        post = session.get(ArtPost, post_id)
    if post is None:
        raise HTTPException(404)
    _account(request, post.account_key)
    return post


def _asset(request: Request, asset_id: str) -> ArtAsset:
    with svc_of(request).session_factory() as session:
        asset = session.get(ArtAsset, asset_id)
    if asset is None:
        raise HTTPException(404)
    _batch(request, asset.batch_id)
    return asset


def _plan(request: Request, plan_id: str) -> ArtPlan:
    with svc_of(request).session_factory() as session:
        plan = session.get(ArtPlan, plan_id)
    if plan is None:
        raise HTTPException(404)
    _batch(request, plan.batch_id)
    return plan


Account = Annotated[str, Depends(_account)]
Batch = Annotated[ArtBatch, Depends(_batch)]
Post = Annotated[ArtPost, Depends(_post)]
Asset = Annotated[ArtAsset, Depends(_asset)]
Plan = Annotated[ArtPlan, Depends(_plan)]


# --- forms -------------------------------------------------------------------------------


async def _with_form[T](
    request: Request, work: Callable[[FormData, Path], T], *, max_fields: int = 60
) -> T:
    """Run ``work(form, folder)`` in a thread; the folder is for uploads and goes away."""
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        raise ArtError(TOO_BIG)
    root = svc_of(request).settings.data_dir / "tmp"
    root.mkdir(parents=True, exist_ok=True)
    async with request.form(max_files=1, max_fields=max_fields) as form:
        with tempfile.TemporaryDirectory(prefix="art-", dir=root) as tmp:
            return await run_in_threadpool(work, form, Path(tmp))


def _seconds(form: FormData, name: str) -> float | None:
    """``0:42``, ``1:05.5`` or ``7``; None when empty."""
    try:
        value = parse_clock(form_text(form, name, 12))
    except ValueError as exc:
        raise ArtError("Escribe el momento como 0:42") from exc
    if value is not None and not 0 <= value < math.inf:
        raise ArtError("Escribe el momento como 0:42")
    return value


def _prepare_drafts(request: Request, batch_id: str) -> None:
    """Queue the posts of the batch that lost their copies: this one and any that gave a piece."""
    svc = svc_of(request)
    with svc.session_factory() as session:
        drafts = session.scalars(
            select(ArtPost).where(ArtPost.batch_id == batch_id, ArtPost.state == ArtState.draft)
        )
        waiting = [post.id for post in drafts if not needs_song(post)]
    for post_id in waiting:
        queue_of(request).submit("art", None, partial(posts.prepare_post, svc, post_id))


async def _edit(
    request: Request,
    post: ArtPost,
    change: Callable[[FormData, Path], None],
    *,
    copies: bool,
    max_fields: int = 60,
) -> None:
    """Apply a change of the editor; ``copies`` says whether the files have to be made again."""
    if post.state is ArtState.approved:  # an old tab must not take the approval away
        raise ArtError(APPROVED)

    def work(form: FormData, folder: Path) -> None:
        change(form, folder)
        if copies:
            _prepare_drafts(request, post.batch_id)

    await _with_form(request, work, max_fields=max_fields)


def _state(request: Request, post_id: str, *, cuts_oob: str = "") -> Response:
    ctx = art_view.state_ctx(svc_of(request), _post(request, post_id))
    show_cuts = bool(
        ctx["editable"]
        and ctx["cuts"] is not None
        and (cuts_oob == "locked" or (cuts_oob == "ready" and not ctx["waiting"]))
    )
    return render(
        request,
        "partials/art_state.html",
        **ctx,
        oob_cuts=ctx["cuts"] if show_cuts else None,
        lock_cuts=cuts_oob == "locked",
    )


def _queue_texts_and_prepare(request: Request, batch_id: str, to_write: Sequence[str]) -> None:
    """Queue text writing before preparing copies so newly created posts never stay empty."""
    svc = svc_of(request)
    for post_id in to_write:
        queue_of(request).submit("art", None, partial(write.write_text, svc, post_id))
    _prepare_drafts(request, batch_id)


def _render_card(request: Request, post_id: str, *, part: str = "") -> Response:
    ctx = art_view.card_ctx(svc_of(request), _post(request, post_id))
    if part == "text":
        return render(request, "partials/art_card_top.html", **ctx)
    return render(request, "partials/art_card.html", **ctx, oob_bar=True)


def _refresh() -> Response:
    return Response(headers={"HX-Refresh": "true"})


def _go(url: str) -> Response:
    return Response(headers={"HX-Redirect": url})


# --- account and batch -------------------------------------------------------------------


@router.get("")
def first_account(request: Request):
    keys = list(svc_of(request).settings.art_accounts)
    if not keys:
        raise HTTPException(404)
    return RedirectResponse(f"/art/{keys[0]}", status_code=303)


@router.get("/{key}")
def account_page(request: Request, key: Account):
    return render(
        request, "art_account.html", nav="art", **art_view.account_ctx(svc_of(request), key)
    )


@router.post("/{key}/batches")
async def new_batch(request: Request, key: Account):
    def create(form: FormData, _folder: Path) -> str:
        return create_batch(svc_of(request), key, form_text(form, "note", 200))

    batch_id = await _with_form(request, create)
    return JSONResponse({"id": batch_id, "url": f"/art/batches/{batch_id}"}, 201)


@router.post("/{key}/rhythm")
async def change_rhythm(request: Request, key: Account):
    """Days and time for what is approved from now on; the dates already given stay."""

    def save(form: FormData, _folder: Path) -> None:
        try:
            days = tuple(sorted({int(d) for d in form.getlist("days")}))
            rhythm = Rhythm(days, form_text(form, "time", 5))
        except ValueError as exc:
            raise ArtError("Elige al menos un día y una hora") from exc
        save_rhythm(svc_of(request).settings.data_dir, key, rhythm)

    await _with_form(request, save)
    return flash(request, "Ritmo guardado: vale para lo que apruebes desde ahora", kind="ok")


@router.post("/batches/{batch_id}/assets")
async def upload_asset(request: Request, batch: Batch):
    """One file per request, so that a bad connection only repeats that one."""

    def store(form: FormData, folder: Path) -> str:
        upload = form.get("file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            raise ArtError("Elige una foto o un video")
        path = folder / "piece"
        with path.open("wb") as out:
            shutil.copyfileobj(upload.file, out, 1024 * 1024)
        return add_asset(svc_of(request), batch.id, path)

    try:
        return JSONResponse({"id": await _with_form(request, store)}, 201)
    except ArtError as exc:
        return JSONResponse({"error": str(exc)}, 422)


@router.get("/batches/{batch_id}")
def batch_page(request: Request, batch: Batch):
    svc = svc_of(request)
    return render(
        request,
        "art_batch.html",
        nav="art",
        **art_view.batch_ctx(svc, batch),
        **art_proposals_view.proposals_ctx(svc, batch),
    )


@router.get("/batches/{batch_id}/proposals")
def batch_proposals(request: Request, batch: Batch):
    return render(
        request,
        "partials/art_proposals.html",
        **art_proposals_view.proposals_ctx(svc_of(request), batch),
    )


@router.post("/batches/{batch_id}/proposals")
async def ask_proposals(request: Request, batch: Batch):
    svc = svc_of(request)

    def start(form: FormData, _folder: Path) -> None:
        plan_id, created = plans.start_plan(svc, batch.id, form_text(form, "hint", 500))
        if created:
            queue_of(request).submit("art", None, partial(plans.think, svc, plan_id))

    await _with_form(request, start)
    return render(
        request, "partials/art_proposals.html", **art_proposals_view.proposals_ctx(svc, batch)
    )


@router.post("/plans/{plan_id}/use")
async def use_plan(request: Request, plan: Plan):
    svc = svc_of(request)

    def apply(form: FormData, _folder: Path) -> list[str] | None:
        raw_opt = form_text(form, "option", 20)
        try:
            index = int(raw_opt)
        except ValueError as exc:
            raise ArtError("Esa propuesta ya no existe") from exc
        confirm = form_text(form, "confirm", 5) == "1"
        try:
            created_ids = plans.apply_option(svc, plan.id, index, confirm=confirm)
        except plans.NeedsConfirm as exc:
            return exc.lost
        now = svc.clock()
        to_write: list[str] = []
        if created_ids:
            with svc.session_factory() as session:
                rows = session.scalars(select(ArtPost).where(ArtPost.id.in_(created_ids)))
                by_id = {row.id: row for row in rows}
                for post_id in created_ids:
                    row = by_id.get(post_id)
                    if (
                        row is not None
                        and not (row.caption or "").strip()
                        and not write.is_writing(row, now)
                    ):
                        row.writing_at = now
                        row.updated_at = now
                        to_write.append(post_id)
                if to_write:
                    session.commit()
        _queue_texts_and_prepare(request, plan.batch_id, to_write)
        return None

    lost = await _with_form(request, apply)
    if lost is not None:
        message = f"Se perderían cambios tuyos. {'. '.join(lost)}. ¿Cambiar de propuesta?"
        trigger = json.dumps({"art-confirm": message}, ensure_ascii=True)
        return Response(status_code=409, headers={"HX-Trigger": trigger})
    return _refresh()


@router.post("/batches/{batch_id}/approve-ready")
def approve_ready(request: Request, batch: Batch):
    svc = svc_of(request)
    count, reasons = plans.approve_ready(svc, batch.id)
    return render(
        request,
        "partials/art_posts.html",
        **art_view.batch_posts_ctx(svc, batch, approved=count, reasons=reasons),
    )


@router.post("/batches/{batch_id}/delete")
def delete_batch(request: Request, batch: Batch):
    batches.delete_batch(svc_of(request), batch.id)
    return _go(f"/art/{batch.account_key}")


@router.post("/batches/{batch_id}/posts")
async def new_posts(request: Request, batch: Batch):
    svc, url = svc_of(request), f"/art/batches/{batch.id}"

    def create(form: FormData, _folder: Path) -> str:
        with svc.session_factory() as session:
            assets = batch_assets(session, batch.id)
            order = {a.id: n for n, a in enumerate(assets)}
            by_id = {a.id: a for a in assets}
            by_num = {n + 1: a.id for n, a in enumerate(assets)}
            used = set(session.scalars(select(ArtPostItem.asset_id)))
        chosen = {v for v in form.getlist("asset") if isinstance(v, str)}
        pieces = sorted(chosen, key=lambda i: order.get(i, len(order)))
        mode = form_text(form, "mode")
        to_write: list[str] = []

        def make_one(asset_ids: list[str], *, edit: bool = False, one_each: bool = False) -> str:
            draft = None
            if asset_ids and all(aid in by_id for aid in asset_ids):
                kind: Kind = (
                    "edit" if edit else posts.post_format([by_id[aid].kind for aid in asset_ids])
                )
                with svc.session_factory() as session:
                    draft = write.suggested(session, batch.id, asset_ids, kind, one_each=one_each)
            maker = posts.create_edit if edit else posts.create_post
            if draft is not None:
                alt = {by_num[n]: txt for n, txt in draft.alt.items() if n in by_num}
                return maker(
                    svc,
                    batch.id,
                    asset_ids,
                    caption=draft.caption,
                    hashtags=draft.hashtags,
                    alt=alt,
                )
            post_id = maker(svc, batch.id, asset_ids, writing_at=svc.clock())
            to_write.append(post_id)
            return post_id

        if mode == "one":
            target = f"/art/posts/{make_one(pieces)}"
        elif mode == "edit":
            target = f"/art/posts/{make_one(pieces, edit=True)}"
        else:
            pieces = pieces or [i for i in order if i not in used]
            if not pieces:
                raise ArtError("No quedan piezas sin usar")
            for piece in pieces:
                make_one([piece], one_each=True)
            target = url

        _queue_texts_and_prepare(request, batch.id, to_write)
        return target

    return _go(await _with_form(request, create))


# --- one post ----------------------------------------------------------------------------


@router.get("/posts/{post_id}")
def post_page(request: Request, post: Post):
    return render(request, "art_post.html", nav="art", **art_view.post_ctx(svc_of(request), post))


@router.get("/posts/{post_id}/card")
def post_card(request: Request, post: Post, part: str = ""):
    return _render_card(request, post.id, part=part)


@router.post("/posts/{post_id}/card")
async def post_card_song(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        link = form_text(form, "sound_link")
        if not link:
            raise ArtError("Pega el link de la canción")
        spec = posts.SoundSpec("link", link, form_text(form, "sound_start"))
        posts.set_sound(svc_of(request), post.id, spec)

    await _edit(request, post, change, copies=True)
    return _render_card(request, post.id)


@router.get("/posts/{post_id}/state")
def post_state(request: Request, post: Post):
    return _state(request, post.id, cuts_oob="ready")


@router.get("/posts/{post_id}/text")
def post_text(request: Request, post: Post):
    return render(request, "partials/art_text.html", **art_view.text_ctx(svc_of(request), post))


@router.post("/posts/{post_id}/suggest")
def suggest_text(request: Request, post: Post):
    svc = svc_of(request)
    if post.state is ArtState.approved:
        raise ArtError(APPROVED)
    now = svc.clock()
    should_submit = False
    with svc.session_factory() as session:
        current = session.get(ArtPost, post.id)
        if current is None:
            raise HTTPException(404)
        if current.state is ArtState.approved:
            raise ArtError(APPROVED)
        if (current.caption or "").strip():
            raise ArtError("Esta publicación ya tiene texto")
        if not write.is_writing(current, now):
            current.writing_at = now
            current.updated_at = now
            session.commit()
            should_submit = True
    if should_submit:
        queue_of(request).submit("art", None, partial(write.write_text, svc, post.id))
    return render(
        request, "partials/art_text.html", **art_view.text_ctx(svc, _post(request, post.id))
    )


def _rearranged(ids: list[str], do: str, asset_id: str) -> list[str]:
    if do == "add":
        return ids if asset_id in ids else [*ids, asset_id]
    if asset_id not in ids:
        raise ArtError("Esa pieza no está en la publicación")
    at, rest = ids.index(asset_id), [i for i in ids if i != asset_id]
    if do == "remove":
        return rest
    if do not in ("up", "down"):
        raise ArtError("No conozco ese cambio")
    rest.insert(max(0, at - 1) if do == "up" else at + 1, asset_id)
    return rest


@router.post("/posts/{post_id}/items")
async def change_items(request: Request, post: Post):
    svc = svc_of(request)

    def change(form: FormData, _folder: Path) -> None:
        asset = _asset(request, form_text(form, "asset"))
        with svc.session_factory() as session:
            ids = [a.id for _, a in load_pieces(session, post.id)]
        wanted = _rearranged(ids, form_text(form, "do"), asset.id)
        if wanted != ids:
            posts.set_items(svc, post.id, wanted)

    await _edit(request, post, change, copies=True)
    return _refresh()


@router.post("/posts/{post_id}/text")
async def change_text(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        tags = [t for t in re.split(r"[\s,#]+", form_text(form, "hashtags", 1000)) if t]
        alt = {k[4:]: str(v)[:1000] for k, v in form.items() if k.startswith("alt_")}
        posts.set_text(svc_of(request), post.id, form_text(form, "caption", 10_000), tags, alt)

    await _edit(request, post, change, copies=False)
    return _state(request, post.id)


@router.post("/posts/{post_id}/sound")
async def change_sound(request: Request, post: Post):
    def change(form: FormData, folder: Path) -> None:
        kind = form_text(form, "sound")
        try:
            song = save_upload(form, "sound_file", SOUND_EXTS, folder) if kind == "file" else None
        except TerminalArtError as exc:
            raise ArtError(str(exc)) from exc
        spec = posts.SoundSpec(kind, form_text(form, "sound_link"), form_text(form, "sound_start"))
        posts.set_sound(svc_of(request), post.id, spec, song)

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/cuts")
async def change_cuts(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        try:
            version = int(form_text(form, "version", 12))
        except ValueError as exc:
            raise ArtError("El edit cambió: recarga la página") from exc
        raw_cuts, raw_secs = form.getlist("cut"), form.getlist("seconds")
        if len(raw_cuts) != len(raw_secs):
            raise ArtError("No pude leer los tramos: recarga la página")
        rows: list[tuple[int, float]] = []
        for raw_cut, raw_sec in zip(raw_cuts, raw_secs, strict=True):
            if not isinstance(raw_cut, str) or not isinstance(raw_sec, str):
                raise ArtError("No pude leer los tramos: recarga la página")
            try:
                rows.append((int(raw_cut), float(raw_sec)))
            except ValueError as exc:
                raise ArtError("No pude leer los tramos: recarga la página") from exc
        posts.change_cuts(svc_of(request), post.id, version, rows)

    await _edit(request, post, change, copies=True, max_fields=250)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/cuts/again")
async def ask_again(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        posts.ask_again(svc_of(request), post.id, form_text(form, "hint", 500))

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/cuts/version")
async def use_version(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        try:
            n = int(form_text(form, "n", 12))
        except ValueError as exc:
            raise ArtError("Esa versión ya no existe") from exc
        posts.use_version(svc_of(request), post.id, n)

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/life")
async def change_life(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        raw = form_text(form, "on", 4)
        if raw not in ("0", "1"):
            raise ArtError("No entendí ese cambio")
        posts.set_life(svc_of(request), post.id, raw == "1")

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


def _parse_life_pieces(form: FormData) -> list[tuple[str, int]]:
    selected: list[tuple[str, int]] = []
    for raw in form.getlist("piece"):
        if not isinstance(raw, str):
            raise ArtError("No pude leer los trazos elegidos")
        asset_id, sep, raw_idx = raw.partition(":")
        if not sep or not asset_id or not raw_idx.isascii() or not raw_idx.isdigit():
            raise ArtError("No pude leer los trazos elegidos")
        selected.append((asset_id, int(raw_idx)))
    return selected


@router.post("/posts/{post_id}/life/adjust")
async def adjust_life(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        strength = form_text(form, "strength", 20)
        selected = _parse_life_pieces(form)
        posts.adjust_life(svc_of(request), post.id, strength, selected)

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/video")
async def change_video(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        start, end, cover = (_seconds(form, name) for name in ("start", "end", "cover"))
        posts.set_video(svc_of(request), post.id, start=start, end=end, cover=cover)

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/piece")
async def change_piece(request: Request, post: Post):
    def change(form: FormData, _folder: Path) -> None:
        posts.set_piece(
            svc_of(request),
            post.id,
            form_text(form, "asset"),
            crop="crop" in form,
            facebook_reel="facebook_reel" in form,
        )

    await _edit(request, post, change, copies=True)
    return _state(request, post.id, cuts_oob="locked")


@router.post("/posts/{post_id}/plan")
async def change_plan(request: Request, post: Post):
    svc = svc_of(request)

    def change(form: FormData, _folder: Path) -> None:
        when = form_text(form, "when", 30)
        try:
            date = parse_local(when, tz_of(svc)) if when else None
        except ValueError as exc:
            raise ArtError("No entendí la fecha: elígela en el calendario") from exc
        posts.set_plan(svc, post.id, date, form.getlist("networks"))

    await _edit(request, post, change, copies=False)
    return _state(request, post.id)


@router.post("/posts/{post_id}/prepare")
async def prepare(request: Request, post: Post):
    await _edit(
        request, post, lambda *_: posts.prepare_again(svc_of(request), post.id), copies=True
    )
    return _refresh()


@router.post("/posts/{post_id}/approve")
def approve(request: Request, post: Post):
    posts.approve_post(svc_of(request), post.id)
    return _refresh()


@router.post("/posts/{post_id}/unapprove")
def unapprove(request: Request, post: Post):
    posts.unapprove_post(svc_of(request), post.id)
    return _refresh()


@router.post("/posts/{post_id}/delete")
def delete(request: Request, post: Post):
    posts.delete_post(svc_of(request), post.id)
    return _go(f"/art/batches/{post.batch_id}")


@router.post("/publications/{publication_id}/retry")
def retry(request: Request, publication_id: str):
    with svc_of(request).session_factory() as session:
        row = session.get(ArtPublication, publication_id)
    if row is None:
        raise HTTPException(404)
    _post(request, row.post_id)
    try:
        runner.retry_art(svc_of(request), row.id)
    except LookupError as exc:
        raise ArtError("Esa publicación ya no está con error") from exc
    return _refresh()


# --- files -------------------------------------------------------------------------------


@router.get("/assets/{asset_id}/thumb")
def asset_thumb(request: Request, asset: Asset):
    try:
        path = thumbnail(svc_of(request), asset)
    except ArtError as exc:
        raise HTTPException(404) from exc
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": THUMB_CACHE})


def _parse_spot(x: str | None, y: str | None, w: str | None) -> Spot | None:
    if x is None and y is None and w is None:
        return None
    if x is None or y is None or w is None:
        raise HTTPException(404)
    try:
        fx, fy, fw = float(x), float(y), float(w)
    except ValueError as exc:
        raise HTTPException(404) from exc
    if not all(math.isfinite(v) for v in (fx, fy, fw)):
        raise HTTPException(404)
    if not (0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0 and 0.0 < fw <= 1.0):
        raise HTTPException(404)
    return Spot(fx, fy, fw)


def _parse_scene(raw: str | None) -> Scene | None:
    if raw is None:
        return None
    try:
        numbers = [float(part) for part in raw.split(",")]
    except ValueError as exc:
        raise HTTPException(404) from exc
    scene = scene_from_dict({"work": numbers[:4], "clean": numbers[4:]})
    if scene is None:
        raise HTTPException(404)
    return scene


@router.get("/assets/{asset_id}/frame")
def asset_frame(
    request: Request,
    asset: Asset,
    x: str | None = None,
    y: str | None = None,
    w: str | None = None,
    scene: str | None = None,
):
    if asset.kind != "photo":
        raise HTTPException(404)
    spot = _parse_spot(x, y, w)
    view = Framing("whole" if spot is None else "detail", spot, scene=_parse_scene(scene))
    try:
        path = thumbnail(svc_of(request), asset)
    except ArtError as exc:
        raise HTTPException(404) from exc
    with Image.open(path) as img:
        size = (asset.width or img.width, asset.height or img.height)
        canvas = art_view.draw_frame(img, view, size)
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=82)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": THUMB_CACHE})


@router.get("/posts/{post_id}/files/{name}")
def post_file(request: Request, post: Post, name: str):
    svc = svc_of(request)
    with svc.session_factory() as session:
        names = expected_copies(post, load_pieces(session, post.id))
    path = post_dir(svc, post) / name
    if name not in names or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "private, no-cache"})
