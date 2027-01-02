"""Delete an art batch completely without racing with active publishing."""

from __future__ import annotations

import shutil

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from bscode_studio.art.intake import ArtError, batch_dir
from bscode_studio.db.models import (
    ArtAsset,
    ArtBatch,
    ArtPlan,
    ArtPost,
    ArtPostItem,
    ArtPublication,
)
from bscode_studio.domain.enums import ArtState, PubStatus
from bscode_studio.pipeline.services import Services

_PUBLISHING_MSG = "Se está publicando ahora: elimina el lote cuando termine"


def delete_batch(svc: Services, batch_id: str) -> None:
    """Delete a batch, all of its database rows, and its folder on disk.

    Refuses without modifying anything if any publication of the batch is currently
    ``publishing``, repeating the status predicate in ``WHERE`` so a concurrent
    runner claim wins.
    """
    with svc.session_factory() as session:
        batch = session.get(ArtBatch, batch_id)
        if batch is None:
            raise ArtError("Ese lote ya no existe")

        post_ids = list(session.scalars(select(ArtPost.id).where(ArtPost.batch_id == batch_id)))
        if post_ids:
            pubs = list(
                session.scalars(select(ArtPublication).where(ArtPublication.post_id.in_(post_ids)))
            )
            if any(p.status is PubStatus.publishing for p in pubs):
                raise ArtError(_PUBLISHING_MSG)
            res = session.execute(
                delete(ArtPublication).where(
                    ArtPublication.post_id.in_(post_ids),
                    ArtPublication.status != PubStatus.publishing,
                )
            )
            still = session.scalar(
                select(ArtPublication.id).where(ArtPublication.post_id.in_(post_ids)).limit(1)
            )
            if res.rowcount != len(pubs) or still is not None:
                session.rollback()
                raise ArtError(_PUBLISHING_MSG)
            session.execute(delete(ArtPostItem).where(ArtPostItem.post_id.in_(post_ids)))

        session.execute(delete(ArtPost).where(ArtPost.batch_id == batch_id))
        session.execute(delete(ArtPlan).where(ArtPlan.batch_id == batch_id))
        session.execute(delete(ArtAsset).where(ArtAsset.batch_id == batch_id))
        session.execute(delete(ArtBatch).where(ArtBatch.id == batch_id))
        session.commit()

    shutil.rmtree(batch_dir(svc, batch_id), ignore_errors=True)


def delete_question(session: Session, batch: ArtBatch, title: str) -> str:
    """Build the Spanish confirmation message for deleting ``batch``."""
    name = (batch.note or "").strip() or title
    pieces = int(
        session.scalar(
            select(func.count()).select_from(ArtAsset).where(ArtAsset.batch_id == batch.id)
        )
        or 0
    )
    batch_posts = list(session.scalars(select(ArtPost).where(ArtPost.batch_id == batch.id)))
    post_count = len(batch_posts)

    pubs_by_post: dict[str, list[ArtPublication]] = {}
    if batch_posts:
        for pub in session.scalars(
            select(ArtPublication).where(ArtPublication.post_id.in_([p.id for p in batch_posts]))
        ):
            pubs_by_post.setdefault(pub.post_id, []).append(pub)

    scheduled = 0
    has_published = False
    for post in batch_posts:
        statuses = {p.status for p in pubs_by_post.get(post.id, ())}
        if PubStatus.published in statuses:
            has_published = True
        elif post.state is ArtState.approved and (
            PubStatus.pending in statuses or PubStatus.scheduled in statuses
        ):
            scheduled += 1

    parts = [f"¿Eliminar «{name}»?"]
    items: list[str] = []
    if pieces:
        items.append(f"{pieces} {'pieza' if pieces == 1 else 'piezas'}")
    if post_count:
        items.append(f"{post_count} {'publicación' if post_count == 1 else 'publicaciones'}")
    if items:
        verb = "Se borra" if pieces + post_count == 1 else "Se borran"
        sched_text = ""
        if scheduled == 1:
            sched_text = "; 1 está programada y ya no saldrá"
        elif scheduled > 1:
            sched_text = f"; {scheduled} están programadas y ya no saldrán"
        parts.append(f"{verb} {' y '.join(items)} del panel{sched_text}.")
    if has_published:
        parts.append("Lo ya publicado sigue en Instagram y Facebook.")
    parts.append("No se puede deshacer.")
    return " ".join(parts)
