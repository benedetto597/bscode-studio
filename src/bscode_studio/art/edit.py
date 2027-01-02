"""Edit state, versioning, beat placement, and Claude planning for edited reels."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import asdict
from typing import Any

from PIL import Image
from sqlalchemy import update

from bscode_studio.art.ask import ask_claude
from bscode_studio.art.beats import Pulse, song_pulse, steady
from bscode_studio.art.cuts import (
    MAX_EDIT,
    MIN_EDIT,
    MIN_MATERIAL,
    Cut,
    EditPlan,
    Placed,
    Source,
    edit_prompt,
    edit_schema,
    material,
    parse_plan,
    place,
    rule_cuts,
)
from bscode_studio.art.framing import Scene, Spot, busiest, from_dict, is_empty
from bscode_studio.art.framing import limits as framing_limits
from bscode_studio.art.intake import ArtError, open_photo, original_path
from bscode_studio.art.look import edit_look
from bscode_studio.art.paper import find_scene
from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import ArtAsset, ArtBatch, ArtPost, ArtPostItem
from bscode_studio.domain.enums import ArtState
from bscode_studio.pipeline.services import Services
from bscode_studio.terminal_art.audio import AudioCut, check_audio

log = logging.getLogger(__name__)

KEEP_VERSIONS = 5
_EPS = 1e-6
_EMPTY_SIDE = 400


def _sources(pieces: Sequence[tuple[ArtPostItem, ArtAsset] | ArtAsset]) -> list[Source]:
    out: list[Source] = []
    for pos, entry in enumerate(pieces):
        asset = entry[1] if isinstance(entry, tuple) else entry
        out.append(
            Source(
                piece=pos + 1,
                asset_id=asset.id,
                kind=asset.kind,
                duration=asset.duration,
                size=(asset.width, asset.height) if asset.width and asset.height else None,
            )
        )
    return out


def _cut_to_dict(cut: Cut) -> dict[str, Any]:
    data = asdict(cut)
    data["framing"] = cut.framing.as_dict() if cut.framing is not None else None
    return data


def _cut_from_dict(raw: dict[str, Any]) -> Cut:
    return Cut(
        asset_id=str(raw["asset_id"]),
        start=float(raw["start"]),
        seconds=float(raw["seconds"]),
        shows=str(raw.get("shows", "")),
        why=str(raw.get("why", "")),
        finished=bool(raw.get("finished", False)),
        cover=bool(raw.get("cover", False)),
        framing=from_dict(raw["framing"]) if raw.get("framing") else None,
    )


def _find_version(edit: dict[str, Any]) -> dict[str, Any] | None:
    current = edit.get("current")
    if current is None:
        return None
    for ver in edit.get("versions") or ():
        if ver.get("n") == current:
            return ver
    return None


def _song_key(song: AudioCut) -> str:
    st = song.path.stat()
    return f"{song.path.name}:{st.st_size}:{st.st_mtime_ns}:{song.start:.3f}"


def _resolve_pulse(
    edit: dict[str, Any], song: AudioCut | None
) -> tuple[float, Pulse, dict[str, Any]]:
    if song is None:
        pulse = steady(MAX_EDIT)
        return (
            MAX_EDIT,
            pulse,
            {"song": "", "times": list(pulse.times), "bpm": pulse.bpm, "clear": pulse.clear},
        )
    room = song_room(check_audio(song), song.start)
    key = _song_key(song)
    cached = edit.get("pulse")
    if isinstance(cached, dict) and cached.get("song") == key and cached.get("times") is not None:
        pulse = Pulse(
            times=tuple(float(t) for t in cached["times"]),
            bpm=float(cached["bpm"]),
            clear=bool(cached["clear"]),
        )
        return room, pulse, dict(cached)
    pulse = song_pulse(song.path, song.start, room)
    return (
        room,
        pulse,
        {"song": key, "times": list(pulse.times), "bpm": pulse.bpm, "clear": pulse.clear},
    )


def _default_cover(cuts: Sequence[Cut]) -> float:
    """Middle of the cut marked cover, else first finished cut, else first cut."""
    pick = next(
        (i for i, c in enumerate(cuts) if c.cover),
        next((i for i, c in enumerate(cuts) if c.finished), 0),
    )
    offset = sum(c.seconds for c in cuts[:pick])
    return float(offset + cuts[pick].seconds / 2)


def check_material(pieces: Sequence[tuple[ArtPostItem, ArtAsset] | ArtAsset]) -> None:
    """Ensure the selected pieces sum to at least 9 seconds of usable material."""
    if round(material(_sources(pieces)), 1) < MIN_MATERIAL:
        raise ArtError("Estos clips son muy cortos para un edit: deben sumar al menos 9 segundos")


def song_room(duration: float, start: float) -> float:
    """Usable seconds of song from ``start`` (at most 60 s), requiring at least 9 s."""
    room = min(MAX_EDIT, float(duration) - float(start))
    if room < MIN_MATERIAL:
        raise ArtError("Desde ahí quedan menos de 9 segundos de canción: elige otro comienzo")
    return room


def add_version(
    edit: dict[str, Any],
    cuts: Sequence[Cut | dict[str, Any]],
    *,
    by: str,
    hint: str = "",
    why: str = "",
) -> dict[str, Any]:
    """Append a new version, make it current, keep the last ``KEEP_VERSIONS``, and clear ask."""
    versions = list(edit.get("versions") or ())
    next_n = max((int(v["n"]) for v in versions), default=0) + 1
    serialized = [_cut_to_dict(c) if isinstance(c, Cut) else dict(c) for c in cuts]
    entry = {"n": next_n, "by": by, "hint": hint, "why": why, "cuts": serialized}
    return {
        **edit,
        "versions": [*versions, entry][-KEEP_VERSIONS:],
        "current": next_n,
        "ask": None,
        "unanswered": False,
    }


def drop_pieces(post: ArtPost, kept: set[str]) -> None:
    """Remove cuts of dropped pieces; discard versions left under ``MIN_EDIT``."""
    edit = post.edit or {}
    if not edit:
        return
    shown = [dict(c) for c in edit.get("cuts") or () if c.get("asset_id") in kept]
    kept_versions: list[dict[str, Any]] = []
    for ver in edit.get("versions") or ():
        v_cuts = [dict(c) for c in ver.get("cuts") or () if c.get("asset_id") in kept]
        total = sum(float(c["seconds"]) for c in v_cuts)
        if v_cuts and total >= MIN_EDIT - _EPS:
            kept_versions.append({**ver, "cuts": v_cuts})

    current = edit.get("current")
    if current is not None and not any(v.get("n") == current for v in kept_versions):
        current = None
        shown = []

    new_edit: dict[str, Any] = {
        **edit,
        "versions": kept_versions,
        "current": current,
        "cuts": shown,
    }
    if current is None:
        new_edit["shortened"] = False
        new_edit.pop("cover", None)
    life = edit.get("life")
    if isinstance(life, dict) and isinstance(life.get("photos"), dict):
        new_edit["life"] = {
            **life,
            "photos": {aid: data for aid, data in life["photos"].items() if aid in kept},
        }
    post.edit = new_edit


def _photo_tools(
    svc: Services,
    pieces: Sequence[tuple[ArtPostItem, ArtAsset]],
    *,
    need_spots: bool,
) -> tuple[
    Callable[[str, Spot], bool],
    Callable[[str], Scene | None],
    Callable[[], tuple[dict[str, list[Spot]], dict[str, Scene]]],
]:
    """Lazy per-version photo readers: open each photo at most once and keep only a small copy."""
    photos = {asset.id: asset for _, asset in pieces if asset.kind == "photo"}
    reduced: dict[str, Image.Image | None] = {}
    scenes: dict[str, Scene | None] = {}
    spots: dict[str, list[Spot]] = {}

    def _open(asset_id: str) -> Image.Image | None:
        asset = photos.get(asset_id)
        if asset is None:
            return None
        path = original_path(svc, asset)
        try:
            return open_photo(path)
        except (ArtError, OSError) as exc:
            log.warning("skipping unreadable photo %s: %s", path.name, exc)
            return None

    def _load(asset_id: str, *, with_scene: bool = False) -> None:
        image = _open(asset_id)
        if image is None:
            reduced[asset_id] = None
            scenes[asset_id] = None
            spots[asset_id] = []
            return
        if with_scene or need_spots:
            scene = find_scene(image)
            scenes[asset_id] = scene
            if need_spots:
                spots[asset_id] = busiest(image, 2, scene)
        image.thumbnail((_EMPTY_SIDE, _EMPTY_SIDE), Image.Resampling.BOX)
        reduced[asset_id] = image

    def check_empty(asset_id: str, spot: Spot) -> bool:
        if asset_id not in reduced:
            _load(asset_id)
        small = reduced[asset_id]
        return False if small is None else is_empty(small, spot)

    def scene_of(asset_id: str) -> Scene | None:
        if asset_id not in scenes:
            if asset_id not in reduced:
                _load(asset_id, with_scene=True)
            else:
                small = reduced[asset_id]
                scenes[asset_id] = None if small is None else find_scene(small)
        return scenes[asset_id]

    def photo_rules() -> tuple[dict[str, list[Spot]], dict[str, Scene]]:
        for asset_id in photos:
            if asset_id in spots:
                continue
            image = _open(asset_id)
            if image is None:
                scenes[asset_id] = None
                spots[asset_id] = []
            else:
                scene = scenes[asset_id] if asset_id in scenes else find_scene(image)
                scenes[asset_id] = scene
                spots[asset_id] = busiest(image, 2, scene)
        found = {aid: scene for aid, scene in scenes.items() if scene is not None}
        return spots, found

    return check_empty, scene_of, photo_rules


def _think_version(
    svc: Services,
    edit_state: dict[str, Any],
    pieces: Sequence[tuple[ArtPostItem, ArtAsset]],
    sources: Sequence[Source],
    pulse: Pulse,
    room: float,
    note: str,
    current_ver: dict[str, Any] | None,
) -> dict[str, Any]:
    """Ask Claude for a new edit version, falling back to rules or keeping the current one."""
    ask = edit_state.get("ask")
    hint = "" if ask is None else str(ask)
    before = (
        [_cut_from_dict(c) for c in edit_state.get("cuts") or ()] if current_ver is not None else []
    )
    look = edit_look(svc, [(pos + 1, asset) for pos, (_, asset) in enumerate(pieces)])
    check_empty, scene_of, photo_rules = _photo_tools(svc, pieces, need_spots=(current_ver is None))
    plan: EditPlan | None = None
    if look.sheets:
        try:
            plan = ask_claude(
                svc,
                "art edit",
                lambda error: edit_prompt(
                    look,
                    sources,
                    pulse,
                    room,
                    note=note,
                    hint=hint,
                    error=error,
                    before=before,
                ),
                edit_schema(sources),
                [*look.sheets, *look.rulers],
                lambda raw: parse_plan(
                    raw, sources, pulse, room, empty=check_empty, scene_of=scene_of
                ),
            )
        except AuthorError:
            plan = None

    if plan is not None:
        return add_version(edit_state, plan.cuts, by="claude", hint=hint, why=plan.why)
    if current_ver is not None:
        return {**edit_state, "ask": None, "unanswered": True}
    spots, scenes = photo_rules()
    return add_version(
        edit_state,
        rule_cuts(sources, look.shots, room, spots=spots, scenes=scenes),
        by="rules",
    )


def ensure_cuts(
    svc: Services,
    post_id: str,
    pieces: Sequence[tuple[ArtPostItem, ArtAsset]],
    song: AudioCut | None,
) -> Placed | None:
    """Plan (if needed), place on the song's beat, and persist an edit while ``preparing``."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None or post.state is not ArtState.preparing:
            return None
        batch = session.get(ArtBatch, post.batch_id)
        edit_state = dict(post.edit or {})
        batch_note = (batch.note or "") if batch is not None else ""
        old_cover_second = post.cover_second

    check_material(pieces)
    sources = _sources(pieces)
    room, pulse, pulse_dict = _resolve_pulse(edit_state, song)

    old_cuts = list(edit_state.get("cuts") or ())
    current_ver = _find_version(edit_state)
    if current_ver is None or edit_state.get("ask") is not None:
        edit_state = _think_version(
            svc, edit_state, pieces, sources, pulse, room, batch_note, current_ver
        )
        current_ver = _find_version(edit_state)

    asked = [_cut_from_dict(c) for c in (current_ver or {}).get("cuts") or ()]
    try:
        placed = place(asked, sources, pulse, room)
    except ValueError as exc:
        raise ArtError("No pude cuadrar este edit con la canción: pide otra versión") from exc

    new_cuts = [_cut_to_dict(c) for c in placed.cuts]
    new_cover_second = None if (old_cuts and new_cuts != old_cuts) else old_cover_second
    new_edit = {
        **edit_state,
        "cuts": new_cuts,
        "shortened": placed.shortened,
        "cover": _default_cover(placed.cuts),
        "pulse": pulse_dict,
    }

    with svc.session_factory() as session:
        res = session.execute(
            update(ArtPost)
            .where(ArtPost.id == post_id, ArtPost.state == ArtState.preparing)
            .values(edit=new_edit, cover_second=new_cover_second, updated_at=svc.clock())
        )
        if res.rowcount != 1:
            session.rollback()
            return None
        session.commit()
    return placed


def _format_numbers(nums: Sequence[int]) -> str:
    if len(nums) == 1:
        return str(nums[0])
    head = ", ".join(str(n) for n in nums[:-1])
    return f"{head} y {nums[-1]}"


def _format_unused(nums: Sequence[int]) -> str:
    listed = _format_numbers(nums)
    if len(nums) == 1:
        return f"No usé la pieza {listed}"
    return f"No usé las piezas {listed}"


def _format_small(nums: Sequence[int], *, single_piece: bool) -> str:
    if single_piece:
        return "La foto es pequeña: no me acerqué para que no se vea borrosa"
    listed = _format_numbers(nums)
    if len(nums) == 1:
        return f"La pieza {listed} es pequeña: no me acerqué para que no se vea borrosa"
    return f"Las piezas {listed} son pequeñas: no me acerqué para que no se vean borrosas"


def edit_notices(post: ArtPost, pieces: Sequence[tuple[ArtPostItem, ArtAsset]]) -> list[str]:
    """Return user-facing Spanish notices about an edited reel's beat, source, or pieces."""
    edit = post.edit or {}
    current_ver = _find_version(edit)
    if current_ver is None:
        return []

    photos_only = bool(pieces) and all(asset.kind == "photo" for _, asset in pieces)
    noun = "reel" if photos_only else "edit"

    out: list[str] = []
    pulse = edit.get("pulse")
    if (
        isinstance(pulse, dict)
        and "clear" in pulse
        and not pulse["clear"]
        and (post.sound or {}).get("kind") != "none"
    ):
        out.append("No encontré un ritmo claro en esta canción: corté por tiempo")
    if current_ver.get("by") == "rules":
        out.append(
            f"Este {noun} salió sin Claude, con reglas fijas. Pide «Otra versión» para reintentar"
        )
    if edit.get("unanswered"):
        out.append(
            f"Claude no respondió: dejé el {noun} como estaba. Pide «Otra versión» para reintentar"
        )
    if edit.get("shortened"):
        out.append(f"La canción se acaba antes: acorté el {noun}")
    life = edit.get("life")
    if isinstance(life, dict):
        if life.get("unanswered"):
            out.append(
                "Claude no respondió: los trazos siguen quietos. "
                "Pulsa «Mover los trazos» para reintentar"
            )
        if life.get("nothing"):
            out.append("Esta obra queda mejor quieta: no encontré nada que mover")

    raw_cuts = edit.get("cuts") or ()
    used = {c.get("asset_id") for c in raw_cuts}
    scenes_by_asset: dict[str, Scene] = {}
    for raw_cut in raw_cuts:
        aid = raw_cut.get("asset_id")
        if isinstance(aid, str) and aid not in scenes_by_asset and raw_cut.get("framing"):
            scene = from_dict(raw_cut["framing"]).scene
            if scene is not None:
                scenes_by_asset[aid] = scene
    small = [
        pos + 1
        for pos, (_, asset) in enumerate(pieces)
        if asset.id in used
        and asset.kind == "photo"
        and asset.width
        and asset.height
        and framing_limits((asset.width, asset.height), scenes_by_asset.get(asset.id)) is None
    ]
    if small:
        out.append(_format_small(small, single_piece=(len(pieces) == 1)))

    unused = [pos + 1 for pos, (_, asset) in enumerate(pieces) if asset.id not in used]
    if unused:
        out.append(_format_unused(unused))
    return out
