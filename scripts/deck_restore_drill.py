#!/usr/bin/env python3
"""Restore drill that refuses every target except one guarded ``_test`` database.

The drill calls restic only as a binary. It never opens repository files.
``snapshots`` and ``ls`` read the repository and do not change it. Allowed
subcommands are ``snapshots``, ``ls``, and ``restore``. Each one accepts only
a fixed list of harmless flags. ``restore`` accepts only ``--target``, and
that target is the guarded ``_test`` database. Passwords and URLs stay in the
environment and are not logged. The only deletion is the guarded ``_test``
database, and only after the target guard and a restore.
The report is JSON plus a short Markdown table, data class ``local_only``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from alembic.config import Config
from alembic.script import ScriptDirectory
from jsonschema import Draft202012Validator
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.schemas import DataClass

_DATABASE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{12,64}\Z")
_QUALIFIED_TABLE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\Z")
_TEST_SUFFIX = "_test"
_SNAPSHOT_ID_LENGTH = 12
_MAX_OUTPUT_BYTES = 1024 * 1024

ALLOWED_RESTIC_SUBCOMMANDS = frozenset({"snapshots", "ls", "restore"})
# Read-only output flags, plus ``--target`` for restore. No command, no
# repository option, and no password source.
ALLOWED_RESTIC_FLAGS: dict[str, frozenset[str]] = {
    "snapshots": frozenset({"--compact", "--json", "-q", "--quiet", "-v", "--verbose"}),
    "ls": frozenset({"--json", "--long", "-q", "--quiet", "--recursive", "-v", "--verbose"}),
    "restore": frozenset({"--target"}),
}
_RESTIC_FLAGS_WITH_VALUE: dict[str, frozenset[str]] = {"restore": frozenset({"--target"})}
KNOWN_RESTIC_SUBCOMMANDS = frozenset(
    {
        "backup",
        "cache",
        "cat",
        "check",
        "copy",
        "diff",
        "dump",
        "find",
        "forget",
        "generate",
        "init",
        "key",
        "list",
        "ls",
        "migrate",
        "mount",
        "prune",
        "rebuild-index",
        "recover",
        "repair",
        "restore",
        "snapshots",
        "stats",
        "tag",
        "unlock",
        "version",
    }
)
_CHILD_ENV_KEYS = (
    "PATH",
    "RESTIC_REPOSITORY",
    "RESTIC_PASSWORD",
    "RESTIC_PASSWORD_FILE",
    "FAKE_RESTIC_MODE",
    "FAKE_RESTIC_LOG",
    "FAKE_RESTIC_REVISION",
    "FAKE_RESTIC_TABLES",
    "FAKE_RESTIC_SNAPSHOT",
)
DEFAULT_TABLES = ("public.alembic_version",)
REPORT_DATA_CLASS = DataClass.LOCAL_ONLY.value
_MISSING_DECK_URL_WARNING = "DECK_DATABASE_URL fehlt, Produktionsvergleich entfaellt"
_MISSING_KB_URL_WARNING = "DECK_KB_DATABASE_URL fehlt, Produktionsvergleich entfaellt"
_STEP_NAMES = ("guard", "snapshot", "restore", "verify", "cleanup")
_STEP_STATUSES = ("ok", "rot", "dry_run")
REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "time",
        "snapshot_id",
        "target",
        "steps",
        "status",
        "data_class",
        "warnings",
    ],
    "properties": {
        "time": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"},
        "snapshot_id": {"type": "string", "pattern": r"^[0-9a-f]{0,12}$"},
        "target": {"type": "string", "pattern": r"^$|^[A-Za-z_][A-Za-z0-9_]*_test$"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "status", "duration_ms"],
                "properties": {
                    "name": {"type": "string", "enum": list(_STEP_NAMES)},
                    "status": {"type": "string", "enum": list(_STEP_STATUSES)},
                    "duration_ms": {"type": "integer", "minimum": 0},
                },
            },
        },
        "status": {"type": "string", "enum": list(_STEP_STATUSES)},
        "data_class": {"type": "string", "const": REPORT_DATA_CLASS},
        "warnings": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": [_MISSING_DECK_URL_WARNING, _MISSING_KB_URL_WARNING],
            },
            "uniqueItems": True,
            "maxItems": 2,
        },
    },
}
logger = logging.getLogger("deck.restore_drill")


class DrillError(Exception):
    """Fail-closed drill stop. ``step`` is the step name and the text has no URL."""

    def __init__(self, step: str, message: str) -> None:
        self.step = step
        super().__init__(message)


@dataclass(frozen=True)
class GuardedTarget:
    """Database name that passed the target guard. The URL is not retained."""

    database_name: str


@dataclass(frozen=True)
class DrillConfig:
    """Inputs for one drill. Secrets stay in ``environment`` and are not logged."""

    target: str | None
    deck_database_url: str | None
    deck_kb_database_url: str | None
    restic_bin: str
    timeout_s: float
    dry_run: bool
    tables: tuple[str, ...]
    environment: Mapping[str, str]


@dataclass(frozen=True)
class StepRecord:
    """One drill step. Status is ``ok``, ``rot``, or ``dry_run``."""

    name: str
    status: str
    duration_ms: int


@dataclass(frozen=True)
class Manifest:
    """Checksummed snapshot description returned by ``restic ls``."""

    revision: str
    tables: tuple[tuple[str, int], ...]
    checksum: str

    def as_map(self) -> dict[str, int]:
        return dict(self.tables)


@dataclass(frozen=True)
class DrillOutcome:
    """Result of one drill. ``snapshot_id`` is shortened and ``target`` is a name."""

    status: str
    steps: tuple[StepRecord, ...]
    snapshot_id: str
    target: str
    deletions: tuple[tuple[str, str], ...]
    finished_at: str
    error_step: str
    error_message: str
    warnings: tuple[str, ...] = ()


class DrillDatabase(Protocol):
    """Database operations the drill may perform on the guarded name only."""

    def apply_restore(
        self,
        database_name: str,
        revision: str,
        tables: Mapping[str, int],
    ) -> None:
        """Record the restored revision and selected row counts."""

    def alembic_revision(self, database_name: str) -> str:
        """Return the restored Alembic revision."""

    def table_counts(self, database_name: str, tables: Sequence[str]) -> Mapping[str, int]:
        """Return row counts for the selected tables."""

    def drop_database(self, database_name: str) -> None:
        """Drop the guarded test database and nothing else."""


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


def reject_restic_argv(argv: Sequence[str], *, restore_target: str | None = None) -> str:
    """Return the allowed subcommand or raise before a binary is started.

    Each subcommand accepts only its fixed flag list. ``restore`` accepts only
    ``--target``, and the value must be exactly ``restore_target``.
    """
    if not argv or argv[0].startswith("-") or argv[0] not in ALLOWED_RESTIC_SUBCOMMANDS:
        raise DrillError("restic", "restic subcommand rejected")
    subcommand = argv[0]
    if "--repair" in argv:
        raise DrillError("restic", "restic repair rejected")
    allowed_flags = ALLOWED_RESTIC_FLAGS[subcommand]
    valued_flags = _RESTIC_FLAGS_WITH_VALUE.get(subcommand, frozenset())
    target_value: str | None = None
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in KNOWN_RESTIC_SUBCOMMANDS and token not in ALLOWED_RESTIC_SUBCOMMANDS:
            raise DrillError("restic", "restic subcommand rejected")
        if token.startswith("-"):
            if token not in allowed_flags:
                raise DrillError("restic", "restic flag rejected")
            if token in valued_flags:
                if index + 1 >= len(argv):
                    raise DrillError("restic", "restic flag rejected")
                value = argv[index + 1]
                if value.startswith("-") or "://" in value or _is_path(value):
                    raise DrillError("restic", "restic argument rejected")
                if token == "--target":
                    if target_value is not None:
                        raise DrillError("restic", "restic flag rejected")
                    target_value = value
                index += 2
                continue
            index += 1
            continue
        if "://" in token or _is_path(token):
            raise DrillError("restic", "restic argument rejected")
        index += 1
    if subcommand == "restore" and not _restore_target_allowed(target_value, restore_target):
        raise DrillError("restic", "restic target rejected")
    return subcommand


def assert_restore_destination(
    destination: str,
    guarded: GuardedTarget,
    *,
    deck_database_url: str | None,
    deck_kb_database_url: str | None,
) -> str:
    """Abort before restic when the destination is a path or another database."""
    if _is_path(destination):
        raise DrillError("restore", "restore path rejected")
    try:
        checked = guard_target(
            destination,
            deck_database_url=deck_database_url,
            deck_kb_database_url=deck_kb_database_url,
        )
    except DrillError as error:
        raise DrillError("restore", "restore destination rejected") from error
    if checked.database_name != guarded.database_name:
        raise DrillError("restore", "restore destination is outside the test target")
    return checked.database_name


def assert_deletion_allowed(
    kind: str,
    name: str,
    guarded: GuardedTarget | None,
) -> None:
    """Allow only the guarded ``_test`` database, and only after a successful guard."""
    if guarded is None:
        raise DrillError("cleanup", "cleanup without a successful guard")
    if (
        kind != "database"
        or _is_path(name)
        or name != guarded.database_name
        or not name.endswith(_TEST_SUFFIX)
    ):
        raise DrillError("cleanup", "only the guarded test database may be deleted")


def content_checksum(revision: str, tables: Mapping[str, int]) -> str:
    """Checksum of the revision and the selected row counts."""
    lines = [revision]
    for name in sorted(tables):
        lines.append(f"{name}={int(tables[name])}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def repo_alembic_head(root: Path | None = None) -> str:
    """Return the repository Alembic head without opening a database."""
    repository = root or Path(__file__).resolve().parents[1]
    config = Config(str(repository / "alembic.ini"))
    config.set_main_option("script_location", str(repository / "alembic"))
    head = ScriptDirectory.from_config(config).get_current_head()
    if not isinstance(head, str) or not head:
        raise DrillError("verify", "alembic head missing")
    return head


def invoke_restic(
    binary: str,
    argv: Sequence[str],
    *,
    parent_env: Mapping[str, str],
    timeout_s: float,
    step: str,
    runner: object | None = None,
    restore_target: str | None = None,
) -> bytes:
    """Run one allowlisted restic command. Rejection happens before the binary."""
    reject_restic_argv(argv, restore_target=restore_target)
    if timeout_s <= 0:
        raise DrillError(step, "timeout")
    command = (binary, *argv)
    child_env = _child_env(parent_env)
    try:
        if runner is None:
            completed = subprocess.run(
                command,
                env=child_env,
                timeout=timeout_s,
                capture_output=True,
                check=False,
            )
        else:
            completed = runner(command, env=child_env, timeout_s=timeout_s)  # type: ignore[operator]
    except subprocess.TimeoutExpired as error:
        raise DrillError(step, "timeout") from error
    stdout = getattr(completed, "stdout", b"")
    if not isinstance(stdout, bytes):
        stdout = b""
    if len(stdout) > _MAX_OUTPUT_BYTES:
        raise DrillError(step, "restic output rejected")
    returncode = getattr(completed, "returncode", 1)
    if returncode != 0:
        raise DrillError(step, "restic failed")
    return stdout


def read_database_evidence(
    url: str,
    tables: Sequence[str],
    *,
    deck_database_url: str | None,
    deck_kb_database_url: str | None,
) -> tuple[str, dict[str, int]]:
    """Read the Alembic revision and selected counts. This does not drop or restore."""
    guard_target(
        url,
        deck_database_url=deck_database_url,
        deck_kb_database_url=deck_kb_database_url,
    )
    for qualified in tables:
        _quote_table(qualified)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            revision = connection.scalar(text('SELECT version_num FROM "public"."alembic_version"'))
            counts: dict[str, int] = {}
            for qualified in tables:
                quoted = _quote_table(qualified)
                counts[qualified] = int(
                    connection.scalar(text(f"SELECT count(*) FROM {quoted}")) or 0
                )
    except DrillError:
        raise
    except Exception:
        raise DrillError("verify", "test database could not be read") from None
    finally:
        engine.dispose()
    if not isinstance(revision, str) or not revision:
        raise DrillError("verify", "alembic head mismatch")
    return revision, counts


def production_comparison_warnings(
    deck_database_url: str | None,
    deck_kb_database_url: str | None,
) -> tuple[str, ...]:
    """Name each missing production URL. A blank value is missing, not a match."""
    warnings: list[str] = []
    if deck_database_url is None or not str(deck_database_url).strip():
        warnings.append(_MISSING_DECK_URL_WARNING)
    if deck_kb_database_url is None or not str(deck_kb_database_url).strip():
        warnings.append(_MISSING_KB_URL_WARNING)
    return tuple(warnings)


def run_drill(
    config: DrillConfig,
    database: DrillDatabase | None = None,
    *,
    runner: object | None = None,
) -> DrillOutcome:
    """Select a snapshot, restore it into the guarded database, verify, then clean up."""
    steps: list[StepRecord] = []
    deletions: list[tuple[str, str]] = []
    snapshot_id = ""
    target_name = ""
    error_step = ""
    error_message = ""
    guarded: GuardedTarget | None = None
    comparison_warnings = production_comparison_warnings(
        config.deck_database_url,
        config.deck_kb_database_url,
    )

    def outcome(status: str) -> DrillOutcome:
        for step in steps:
            logger.info(
                "step=%s status=%s duration_ms=%s",
                step.name,
                step.status,
                step.duration_ms,
            )
        return DrillOutcome(
            status=status,
            steps=tuple(steps),
            snapshot_id=snapshot_id,
            target=target_name,
            deletions=tuple(deletions),
            finished_at=_now(),
            error_step=error_step,
            error_message=error_message,
            warnings=comparison_warnings,
        )

    def fail(step_name: str, started: float, error: DrillError) -> DrillOutcome:
        nonlocal error_step, error_message
        error_step = step_name
        error_message = str(error)
        steps.append(StepRecord(step_name, "rot", _elapsed_ms(started)))
        return outcome("rot")

    started = time.perf_counter()
    try:
        guarded = guard_target(
            config.target,
            deck_database_url=config.deck_database_url,
            deck_kb_database_url=config.deck_kb_database_url,
        )
    except DrillError as error:
        return fail("guard", started, error)
    target_name = guarded.database_name
    steps.append(StepRecord("guard", "ok", _elapsed_ms(started)))
    if config.dry_run:
        for name in ("snapshot", "restore", "verify", "cleanup"):
            steps.append(StepRecord(name, "dry_run", 0))
        return outcome("dry_run")

    started = time.perf_counter()
    try:
        listed = invoke_restic(
            config.restic_bin,
            ("snapshots", "--json"),
            parent_env=config.environment,
            timeout_s=config.timeout_s,
            step="snapshot",
            runner=runner,
        )
        full_id = _select_snapshot(listed)
        manifest_bytes = invoke_restic(
            config.restic_bin,
            ("ls", full_id),
            parent_env=config.environment,
            timeout_s=config.timeout_s,
            step="snapshot",
            runner=runner,
        )
        manifest = _parse_manifest(manifest_bytes, config.tables)
    except DrillError as error:
        return fail("snapshot", started, error)
    snapshot_id = full_id[:_SNAPSHOT_ID_LENGTH]
    steps.append(StepRecord("snapshot", "ok", _elapsed_ms(started)))

    started = time.perf_counter()
    try:
        assert_restore_destination(
            guarded.database_name,
            guarded,
            deck_database_url=config.deck_database_url,
            deck_kb_database_url=config.deck_kb_database_url,
        )
        invoke_restic(
            config.restic_bin,
            ("restore", full_id, "--target", guarded.database_name),
            parent_env=config.environment,
            timeout_s=config.timeout_s,
            step="restore",
            runner=runner,
            restore_target=guarded.database_name,
        )
        if database is None:
            raise DrillError("restore", "database port required")
        database.apply_restore(guarded.database_name, manifest.revision, manifest.as_map())
    except DrillError as error:
        return fail("restore", started, error)
    steps.append(StepRecord("restore", "ok", _elapsed_ms(started)))

    started = time.perf_counter()
    try:
        _verify(database, guarded.database_name, config.tables, manifest)
    except DrillError as error:
        steps.append(StepRecord("verify", "rot", _elapsed_ms(started)))
        error_step = "verify"
        error_message = str(error)
        _cleanup(database, guarded, deletions, steps)
        return outcome("rot")
    steps.append(StepRecord("verify", "ok", _elapsed_ms(started)))
    cleanup_error = _cleanup(database, guarded, deletions, steps)
    if cleanup_error is not None:
        error_step = "cleanup"
        error_message = cleanup_error
        return outcome("rot")
    return outcome("ok")


def validate_report(payload: Mapping[str, Any]) -> None:
    """Reject a report that does not match the drill schema. The error has no payload."""
    validator = Draft202012Validator(REPORT_SCHEMA)
    if next(validator.iter_errors(payload), None) is not None:
        raise DrillError("report", "report schema rejected")


def report_payload(outcome: DrillOutcome) -> dict[str, Any]:
    """JSON fields for one drill. The target is only the database name."""
    payload: dict[str, Any] = {
        "time": outcome.finished_at,
        "snapshot_id": outcome.snapshot_id,
        "target": outcome.target,
        "steps": [
            {"name": step.name, "status": step.status, "duration_ms": step.duration_ms}
            for step in outcome.steps
        ],
        "status": outcome.status,
        "data_class": REPORT_DATA_CLASS,
        "warnings": list(outcome.warnings),
    }
    validate_report(payload)
    return payload


def report_markdown(payload: Mapping[str, Any]) -> str:
    """Short Markdown table. It repeats no URL, host, or password."""
    validate_report(payload)
    lines = [
        "| Schritt | Status | Dauer |",
        "| --- | --- | --- |",
    ]
    steps = payload["steps"]
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict):
                lines.append(f"| {step['name']} | {step['status']} | {int(step['duration_ms'])} |")
    lines.extend(
        [
            "",
            f"Zeit: {payload['time']}",
            f"Snapshot: {payload['snapshot_id']}",
            f"Ziel: {payload['target']}",
            f"Gesamt: {payload['status']}",
            f"Klasse: {payload['data_class']}",
        ]
    )
    warnings = payload["warnings"]
    if isinstance(warnings, list):
        for warning in warnings:
            lines.append(f"Warnung: {warning}")
    lines.append("")
    text = "\n".join(lines)
    if "://" in text or "@" in text:
        raise DrillError("report", "report rejected")
    return text


def _verify(
    database: DrillDatabase,
    database_name: str,
    tables: Sequence[str],
    manifest: Manifest,
) -> None:
    revision = database.alembic_revision(database_name)
    raw_counts = database.table_counts(database_name, tables)
    try:
        counts = {name: int(raw_counts[name]) for name in tables}
    except (KeyError, TypeError, ValueError) as error:
        raise DrillError("verify", "table counts mismatch") from error
    head = repo_alembic_head()
    if revision != head or revision != manifest.revision:
        raise DrillError("verify", "alembic head mismatch")
    if counts != manifest.as_map():
        raise DrillError("verify", "table counts mismatch")
    if content_checksum(revision, counts) != manifest.checksum:
        raise DrillError("verify", "checksum mismatch")


def _cleanup(
    database: DrillDatabase,
    guarded: GuardedTarget,
    deletions: list[tuple[str, str]],
    steps: list[StepRecord],
) -> str | None:
    started = time.perf_counter()
    try:
        assert_deletion_allowed("database", guarded.database_name, guarded)
        database.drop_database(guarded.database_name)
    except DrillError as error:
        steps.append(StepRecord("cleanup", "rot", _elapsed_ms(started)))
        return str(error)
    deletions.append(("database", guarded.database_name))
    steps.append(StepRecord("cleanup", "ok", _elapsed_ms(started)))
    return None


def _parse_manifest(payload: bytes, tables: Sequence[str]) -> Manifest:
    try:
        body = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise DrillError("snapshot", "snapshot manifest rejected") from error
    if not isinstance(body, dict):
        raise DrillError("snapshot", "snapshot manifest rejected")
    revision = body.get("revision")
    raw_tables = body.get("tables")
    checksum = body.get("checksum")
    if not isinstance(revision, str) or not revision:
        raise DrillError("snapshot", "snapshot manifest rejected")
    if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise DrillError("snapshot", "snapshot manifest rejected")
    if not isinstance(raw_tables, dict):
        raise DrillError("snapshot", "snapshot manifest rejected")
    parsed: dict[str, int] = {}
    for name in tables:
        _quote_table(name)
        if name not in raw_tables or isinstance(raw_tables[name], bool):
            raise DrillError("snapshot", "snapshot manifest rejected")
        try:
            parsed[name] = int(raw_tables[name])
        except (TypeError, ValueError) as error:
            raise DrillError("snapshot", "snapshot manifest rejected") from error
    if content_checksum(revision, parsed) != checksum:
        raise DrillError("snapshot", "checksum mismatch")
    return Manifest(revision=revision, tables=tuple(parsed.items()), checksum=checksum)


def _select_snapshot(payload: bytes) -> str:
    try:
        rows = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise DrillError("snapshot", "snapshot list rejected") from error
    if not isinstance(rows, list) or not rows:
        raise DrillError("snapshot", "snapshot list rejected")
    chosen_id = ""
    chosen_time = ""
    for row in rows:
        if not isinstance(row, dict):
            raise DrillError("snapshot", "snapshot list rejected")
        snapshot_id = row.get("id")
        stamp = row.get("time")
        if not isinstance(snapshot_id, str) or _SNAPSHOT_ID.fullmatch(snapshot_id) is None:
            raise DrillError("snapshot", "snapshot id rejected")
        if not isinstance(stamp, str):
            raise DrillError("snapshot", "snapshot list rejected")
        if stamp >= chosen_time:
            chosen_time = stamp
            chosen_id = snapshot_id
    return chosen_id


def _child_env(parent: Mapping[str, str]) -> dict[str, str]:
    child: dict[str, str] = {}
    for key in _CHILD_ENV_KEYS:
        value = parent.get(key)
        if value:
            child[key] = value
    child.setdefault("PATH", "/usr/bin:/bin")
    return child


def _quote_table(qualified: str) -> str:
    match = _QUALIFIED_TABLE.fullmatch(qualified)
    if match is None:
        raise DrillError("verify", "table name rejected")
    return f'"{match.group(1)}"."{match.group(2)}"'


def _restore_target_allowed(value: str | None, restore_target: str | None) -> bool:
    """True only when ``--target`` is exactly the guarded ``_test`` database name."""
    if value is None or restore_target is None:
        return False
    if _is_path(restore_target) or "://" in restore_target:
        return False
    if not restore_target.endswith(_TEST_SUFFIX):
        return False
    return value == restore_target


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


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


class _MemoryDatabase:
    """In-process stand-in. It does not open a server or delete a file."""

    def __init__(self) -> None:
        self.revision = ""
        self.tables: dict[str, int] = {}
        self.dropped: list[str] = []

    def apply_restore(
        self,
        database_name: str,
        revision: str,
        tables: Mapping[str, int],
    ) -> None:
        self.revision = revision
        self.tables = {name: int(value) for name, value in tables.items()}

    def alembic_revision(self, database_name: str) -> str:
        return self.revision

    def table_counts(self, database_name: str, tables: Sequence[str]) -> dict[str, int]:
        return {name: self.tables[name] for name in tables}

    def drop_database(self, database_name: str) -> None:
        self.dropped.append(database_name)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one drill from the environment. Exit 1 on ``rot`` and 2 on bad arguments.

    ``DECK_DRILL_TARGET`` is the only target input. A real PostgreSQL drop is not
    performed: the binary contract used here does not load a dump, so dropping a
    live database would delete data this process did not restore.
    """
    parser = argparse.ArgumentParser(
        description="Restore drill against one _test database. No server change."
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--restic-bin", default=None)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--tables", default=",".join(DEFAULT_TABLES))
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as error:
        code = error.code
        return 2 if code is None else int(code)
    if args.timeout <= 0:
        print("invalid timeout", file=sys.stderr)
        return 2
    tables = tuple(part.strip() for part in str(args.tables).split(",") if part.strip())
    try:
        for table in tables:
            _quote_table(table)
    except DrillError:
        print("invalid tables", file=sys.stderr)
        return 2
    if not tables:
        print("invalid tables", file=sys.stderr)
        return 2
    environment = os.environ
    restic_bin = args.restic_bin or environment.get("DECK_DRILL_RESTIC") or "restic"
    config = DrillConfig(
        target=environment.get("DECK_DRILL_TARGET"),
        deck_database_url=environment.get("DECK_DATABASE_URL"),
        deck_kb_database_url=environment.get("DECK_KB_DATABASE_URL"),
        restic_bin=str(restic_bin),
        timeout_s=float(args.timeout),
        dry_run=bool(args.dry_run),
        tables=tables,
        environment=environment,
    )
    database = None if config.dry_run else _MemoryDatabase()
    outcome = run_drill(config, database)
    payload = report_payload(outcome)
    sys.stdout.write(report_markdown(payload))
    sys.stdout.write(json.dumps(payload, sort_keys=True))
    sys.stdout.write("\n")
    if outcome.status == "rot":
        print(f"{outcome.error_step}: {outcome.error_message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
