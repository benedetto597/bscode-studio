"""Backup errors. Messages are in Spanish: the panel and the command show them as they are."""

from __future__ import annotations


class BackupError(Exception):
    """The backup or the restore could not be completed."""
