"""Meta Graph API read helpers shared by Instagram and Facebook."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from bscode_studio.metrics.store import as_int
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

log = logging.getLogger(__name__)


def summary_total(raw: object) -> int | None:
    summary = raw.get("summary") if isinstance(raw, dict) else None
    return as_int(summary.get("total_count")) if isinstance(summary, dict) else None


def _first_insight_value(entry: dict[str, Any]) -> object:
    values = entry.get("values")
    if isinstance(values, list) and values and isinstance(values[0], dict):
        return values[0].get("value")
    return None


def fetch_insights_split(
    gc: GraphClient,
    account_key: str,
    path: str,
    metrics: Sequence[str],
    params: dict[str, object],
    parse_fn: Callable[[dict[str, Any]], None],
) -> tuple[str | None, bool]:
    """Fetch a metric bundle; on Graph error 100 retry each metric alone.

    Returns ``(error_detail, stop_retryable)``. Re-raises ``MetaAuthError``.
    """
    try:
        parse_fn(gc.get(path, metric=",".join(metrics), **params))
        return None, False
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.code != 100:
            log.warning("metrics %s: insights %s failed (%s)", account_key, path, exc)
            return str(exc), exc.retryable
    detail: str | None = None
    for metric in metrics:
        try:
            parse_fn(gc.get(path, metric=metric, **params))
        except MetaAuthError:
            raise
        except PublishError as single_exc:
            if single_exc.code == 100:
                continue
            detail = detail or str(single_exc)
            log.warning("metrics %s: insight %s failed (%s)", account_key, metric, single_exc)
            if single_exc.retryable:
                return detail, True
    return detail, False


def fetch_list(
    gc: GraphClient,
    account_key: str,
    path: str,
    fields: str,
    fallback_fields: str,
    limit: int,
    *,
    fallback_only_on_100: bool,
) -> tuple[list[Any] | None, str | None]:
    """Fetch a paginated list edge, retrying with reduced fields when Meta refuses the full set."""
    try:
        raw = gc.get(path, fields=fields, limit=limit).get("data")
        return (raw if isinstance(raw, list) else []), None
    except MetaAuthError:
        raise
    except PublishError as exc:
        can_retry = exc.code == 100 if fallback_only_on_100 else not exc.retryable
        if not can_retry:
            log.warning("metrics %s: %s failed (%s)", account_key, path, exc)
            return None, str(exc)
    try:
        raw = gc.get(path, fields=fallback_fields, limit=limit).get("data")
        return (raw if isinstance(raw, list) else []), None
    except MetaAuthError:
        raise
    except PublishError as exc:
        log.warning("metrics %s: %s fallback failed (%s)", account_key, path, exc)
        return None, str(exc)


def fetch_item_insights(
    gc: GraphClient,
    path: str,
    metrics: str,
    fallback_metrics: str | None = None,
) -> dict[str, object]:
    """Fetch lifetime insights for one post/reel.

    Re-raises ``MetaAuthError`` and retryable ``PublishError``; non-retryable failures fall back
    (if configured) or return ``{}`` so the post keeps what the list gave.
    """

    def _read(metric_list: str) -> dict[str, object]:
        resp = gc.get(path, metric=metric_list)
        return {
            str(entry["name"]): _first_insight_value(entry)
            for entry in resp.get("data") or []
            if isinstance(entry, dict) and entry.get("name")
        }

    try:
        return _read(metrics)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.retryable:
            raise
        if not fallback_metrics:
            return {}
    try:
        return _read(fallback_metrics)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.retryable:
            raise
        return {}
