#!/usr/bin/env python3
"""Restore drill that refuses every target except one guarded ``_test`` database.

The drill does not open a restic repository, does not read backup files, and
does not log URLs or passwords. Callers pass those only through the environment.
A target that is missing, does not end in ``_test``, or matches a production
URL is rejected before any snapshot, restore, or cleanup.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

_DATABASE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_TEST_SUFFIX = "_test"


class DrillError(Exception):
    """Fail-closed drill stop. ``step`` is the step name and the text has no URL."""

    def __init__(self, step: str, message: str) -> None:
        self.step = step
        super().__init__(message)


@dataclass(frozen=True)
class GuardedTarget:
    """Database name that passed the target guard. The URL is not retained."""

    database_name: str


def guard_target(
    target: str | None,
    *,
    deck_database_url: str | None,
    deck_kb_database_url: str | None,
) -> GuardedTarget:
    """Return the guarded ``_test`` name or raise ``DrillError`` before any action.

    Equality with ``DECK_DATABASE_URL`` or ``DECK_KB_DATABASE_URL`` aborts even
    when that URL's database name ends in ``_test``. The same database name
    inside either production URL aborts as well, including a case-only change.
    """
    if target is None or not str(target).strip():
        raise DrillError("guard", "missing target")
    raw = str(target).strip()
    if _is_path(raw):
        raise DrillError("guard", "target path rejected")
    name = _database_name(raw)
    if name is None or not _DATABASE_NAME.fullmatch(name) or not name.endswith(_TEST_SUFFIX):
        raise DrillError("guard", "target database name must end with _test")
    for production in (deck_database_url, deck_kb_database_url):
        if _matches_production(raw, name, production):
            raise DrillError("guard", "target matches a production database")
    return GuardedTarget(database_name=name)


def _matches_production(raw: str, name: str, production: str | None) -> bool:
    if production is None or not str(production).strip():
        return False
    production_raw = str(production).strip()
    if raw == production_raw:
        return True
    production_name = _database_name(production_raw)
    if production_name is None:
        return False
    return production_name.casefold() == name.casefold()


def _database_name(value: str) -> str | None:
    """Return a bare database name, or the database segment of a URL."""
    if "://" not in value:
        if _DATABASE_NAME.fullmatch(value):
            return value
        return None
    try:
        parsed = make_url(value)
    except (ArgumentError, ValueError):
        return None
    database = parsed.database
    if not database or not _DATABASE_NAME.fullmatch(database):
        return None
    return database


def _is_path(value: str) -> bool:
    """True for a filesystem path. A database URL is not a path."""
    if "://" in value:
        return False
    if value.startswith(("/", "./", "../", "~")) or "\\" in value:
        return True
    return "/" in value
