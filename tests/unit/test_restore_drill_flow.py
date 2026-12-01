"""Restore-drill flow with a fake restic binary. No repository files are opened."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from scripts.deck_restore_drill import (
    ALLOWED_RESTIC_FLAGS,
    ALLOWED_RESTIC_SUBCOMMANDS,
    KNOWN_RESTIC_SUBCOMMANDS,
    DrillConfig,
    DrillError,
    assert_deletion_allowed,
    assert_restore_destination,
    guard_target,
    invoke_restic,
    read_database_evidence,
    reject_restic_argv,
    repo_alembic_head,
    run_drill,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "fake_restic.py"
OK_URL = "postgresql://user:pass@db.example/deck_drill_test"
PROD_URL = "postgresql://user:pass@db.example/deck_test"
KB_URL = "postgresql://user:pass@db.example/deck_kb_test"
PASSWORD = "pass-fixture"
REPOSITORY = "restic:fixture"


class MemoryDatabase:
    def __init__(self) -> None:
        self.applied: list[str] = []
        self.dropped: list[str] = []
        self.revision = ""
        self.tables: dict[str, int] = {}

    def apply_restore(
        self,
        database_name: str,
        revision: str,
        tables: Mapping[str, int],
    ) -> None:
        self.applied.append(database_name)
        self.revision = revision
        self.tables = {name: int(value) for name, value in tables.items()}

    def alembic_revision(self, database_name: str) -> str:
        return self.revision

    def table_counts(self, database_name: str, tables: Sequence[str]) -> dict[str, int]:
        return {name: self.tables[name] for name in tables}

    def drop_database(self, database_name: str) -> None:
        self.dropped.append(database_name)


class RefusingDatabase(MemoryDatabase):
    def apply_restore(
        self,
        database_name: str,
        revision: str,
        tables: Mapping[str, int],
    ) -> None:
        raise AssertionError("restore was applied")

    def drop_database(self, database_name: str) -> None:
        raise AssertionError("database was dropped")


def _config(
    tmp_path: Path,
    *,
    target: str | None = OK_URL,
    mode: str = "ok",
    dry_run: bool = False,
    timeout_s: float = 5,
) -> DrillConfig:
    environment = {
        "PATH": "/usr/bin:/bin",
        "RESTIC_PASSWORD": PASSWORD,
        "RESTIC_REPOSITORY": REPOSITORY,
        "FAKE_RESTIC_LOG": str(tmp_path / "restic.log"),
        "FAKE_RESTIC_REVISION": repo_alembic_head(),
        "FAKE_RESTIC_TABLES": '{"public.alembic_version": 1}',
        "FAKE_RESTIC_MODE": mode,
    }
    return DrillConfig(
        target=target,
        deck_database_url=PROD_URL,
        deck_kb_database_url=KB_URL,
        restic_bin=str(FIXTURE),
        timeout_s=timeout_s,
        dry_run=dry_run,
        tables=("public.alembic_version",),
        environment=environment,
    )


def _log(config: DrillConfig) -> str:
    path = Path(config.environment["FAKE_RESTIC_LOG"])
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def test_allowlist_is_only_snapshots_ls_and_restore() -> None:
    assert ALLOWED_RESTIC_SUBCOMMANDS == frozenset({"snapshots", "ls", "restore"})
    assert {"backup", "forget", "prune", "unlock", "check"}.isdisjoint(ALLOWED_RESTIC_SUBCOMMANDS)
    assert set(ALLOWED_RESTIC_FLAGS) == set(ALLOWED_RESTIC_SUBCOMMANDS)
    assert ALLOWED_RESTIC_FLAGS["restore"] == frozenset({"--target"})
    assert "--password-command" not in ALLOWED_RESTIC_FLAGS["snapshots"]
    assert "-o" not in ALLOWED_RESTIC_FLAGS["snapshots"]
    assert "--option" not in ALLOWED_RESTIC_FLAGS["ls"]


@pytest.mark.parametrize(
    "subcommand",
    sorted(KNOWN_RESTIC_SUBCOMMANDS - ALLOWED_RESTIC_SUBCOMMANDS),
)
def test_other_restic_subcommand_is_rejected_before_the_binary(subcommand: str) -> None:
    def runner(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("binary was called")

    with pytest.raises(DrillError) as caught:
        invoke_restic(
            "restic",
            (subcommand,),
            parent_env={},
            timeout_s=1,
            step="snapshot",
            runner=runner,
        )
    assert caught.value.step == "restic"
    assert str(caught.value) == "restic subcommand rejected"


@pytest.mark.parametrize(
    "argv",
    [
        ("check", "--repair"),
        ("restore", "--repair"),
        ("restore", "0123456789abcdef", "--target", "/tmp/deck_drill_test"),
        ("backup", "deck_drill_test"),
        ("forget", "0123456789abcdef"),
        ("prune",),
        ("unlock",),
    ],
)
def test_forbidden_restic_argv_is_rejected_before_the_binary(argv: tuple[str, ...]) -> None:
    def runner(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("binary was called")

    with pytest.raises(DrillError):
        invoke_restic(
            "restic",
            argv,
            parent_env={},
            timeout_s=1,
            step="restore",
            runner=runner,
        )


@pytest.mark.parametrize(
    "argv",
    [
        ("snapshots", "--password-command", "echo"),
        ("snapshots", "-o", "sftp.command=echo"),
        ("snapshots", "--option", "sftp.command=echo"),
        ("snapshots", "--unknown"),
        ("ls", "--password-command", "echo"),
        ("ls", "-o", "sftp.command=echo"),
        ("restore", "--password-command", "echo", "--target", "deck_drill_test"),
        ("restore", "0123456789abcdef", "--target", "other_test"),
        ("restore", "0123456789abcdef", "--target", "/tmp/deck_drill_test"),
        ("restore", "0123456789abcdef", "--delete", "--target", "deck_drill_test"),
        ("restore", "0123456789abcdef"),
        ("snapshots", "--json", "backup"),
    ],
)
def test_restic_flags_outside_the_allowlist_are_rejected_before_the_binary(
    argv: tuple[str, ...],
) -> None:
    def runner(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("binary was called")

    with pytest.raises(DrillError) as caught:
        invoke_restic(
            "restic",
            argv,
            parent_env={},
            timeout_s=1,
            step="snapshot",
            runner=runner,
            restore_target="deck_drill_test",
        )
    assert caught.value.step == "restic"
    assert "://" not in str(caught.value)
    assert "deck_drill_test" not in str(caught.value)


@pytest.mark.parametrize(
    "argv",
    [
        ("snapshots", "--json"),
        ("snapshots", "--compact", "-q"),
        ("ls", "--long", "0123456789abcdef"),
        ("ls", "0123456789abcdef", "--recursive"),
        ("restore", "0123456789abcdef", "--target", "deck_drill_test"),
    ],
)
def test_allowed_restic_flags_reach_the_runner(argv: tuple[str, ...]) -> None:
    seen: list[tuple[str, ...]] = []

    class Completed:
        returncode = 0
        stdout = b"{}"

    def runner(command: Sequence[str], *, env: Mapping[str, str], timeout_s: float) -> Completed:
        seen.append(tuple(command))
        assert timeout_s == 1
        assert "RESTIC_PASSWORD" not in env
        return Completed()

    reject_restic_argv(argv, restore_target="deck_drill_test")
    invoke_restic(
        "restic",
        argv,
        parent_env={},
        timeout_s=1,
        step="snapshot",
        runner=runner,
        restore_target="deck_drill_test",
    )
    assert seen == [("restic", *argv)]


def test_allowed_subcommand_reaches_the_runner() -> None:
    seen: list[tuple[str, ...]] = []

    class Completed:
        returncode = 0
        stdout = b"[]"

    def runner(command: Sequence[str], *, env: Mapping[str, str], timeout_s: float) -> Completed:
        seen.append(tuple(command))
        assert env["RESTIC_PASSWORD"] == PASSWORD
        assert timeout_s == 1
        return Completed()

    reject_restic_argv(("snapshots", "--json"))
    invoke_restic(
        "restic",
        ("snapshots", "--json"),
        parent_env={"RESTIC_PASSWORD": PASSWORD},
        timeout_s=1,
        step="snapshot",
        runner=runner,
    )
    assert seen == [("restic", "snapshots", "--json")]


def test_deletion_is_only_the_guarded_test_database_after_the_guard() -> None:
    guarded = guard_target("deck_drill_test", deck_database_url=None, deck_kb_database_url=None)
    assert_deletion_allowed("database", guarded.database_name, guarded)
    with pytest.raises(DrillError) as missing_guard:
        assert_deletion_allowed("database", guarded.database_name, None)
    assert missing_guard.value.step == "cleanup"
    for kind, name in (
        ("file", "/tmp/deck_drill_test"),
        ("snapshot", "0123456789abcdef"),
        ("database", "other_test"),
        ("database", "deck_drill_test_extra"),
    ):
        with pytest.raises(DrillError):
            assert_deletion_allowed(kind, name, guarded)


@pytest.mark.parametrize(
    "destination",
    [
        "/tmp/deck_drill_test",
        "./deck_drill_test",
        "backups/deck_drill_test",
        "other_test",
        "postgresql://user:pass@db.example/other_test",
        "postgresql://user:pass@db.example/deck",
        PROD_URL,
    ],
)
def test_restore_outside_the_test_target_is_rejected_before_the_binary(
    destination: str,
) -> None:
    guarded = guard_target(OK_URL, deck_database_url=PROD_URL, deck_kb_database_url=KB_URL)

    def runner(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("binary was called")

    with pytest.raises(DrillError) as caught:
        assert_restore_destination(
            destination,
            guarded,
            deck_database_url=PROD_URL,
            deck_kb_database_url=KB_URL,
        )
        invoke_restic(
            "restic",
            ("restore", "0123456789abcdef", "--target", destination),
            parent_env={},
            timeout_s=1,
            step="restore",
            runner=runner,
        )
    assert caught.value.step == "restore"
    assert "://" not in str(caught.value)


def test_fake_restic_drill_is_ok(tmp_path: Path) -> None:
    config = _config(tmp_path)
    database = MemoryDatabase()
    outcome = run_drill(config, database)
    assert outcome.status == "ok"
    assert outcome.target == "deck_drill_test"
    assert outcome.snapshot_id == "0123456789ab"
    assert [step.name for step in outcome.steps] == [
        "guard",
        "snapshot",
        "restore",
        "verify",
        "cleanup",
    ]
    assert all(step.status == "ok" for step in outcome.steps)
    assert database.applied == ["deck_drill_test"]
    assert database.dropped == ["deck_drill_test"]
    assert outcome.deletions == (("database", "deck_drill_test"),)
    log = _log(config)
    assert "snapshots --json" in log
    assert "ls 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" in log
    assert "--target deck_drill_test" in log
    for forbidden in ("backup", "forget", "prune", "unlock", "check"):
        assert forbidden not in log.split()
    assert PASSWORD not in log
    assert "db.example" not in log
    assert OK_URL not in log


def test_broken_backup_is_rot(tmp_path: Path) -> None:
    config = _config(tmp_path, mode="broken")
    database = RefusingDatabase()
    outcome = run_drill(config, database)
    assert outcome.status == "rot"
    assert outcome.error_step == "snapshot"
    assert outcome.error_message == "restic failed"
    assert database.dropped == []
    assert database.applied == []
    assert any(step.name == "snapshot" and step.status == "rot" for step in outcome.steps)


def test_timeout_is_rot(tmp_path: Path) -> None:
    config = _config(tmp_path, mode="timeout", timeout_s=0.2)
    database = RefusingDatabase()
    outcome = run_drill(config, database)
    assert outcome.status == "rot"
    assert outcome.error_step == "snapshot"
    assert outcome.error_message == "timeout"
    assert database.dropped == []


def test_dry_run_lists_steps_without_execution(tmp_path: Path) -> None:
    config = _config(tmp_path, dry_run=True)
    database = RefusingDatabase()
    outcome = run_drill(config, database)
    assert outcome.status == "dry_run"
    assert [step.status for step in outcome.steps] == [
        "ok",
        "dry_run",
        "dry_run",
        "dry_run",
        "dry_run",
    ]
    assert outcome.deletions == ()
    assert _log(config) == ""
    assert database.dropped == []


def test_guard_failure_does_not_call_restic_or_delete(tmp_path: Path) -> None:
    config = _config(tmp_path, target="postgresql://user:pass@db.example/deck")
    database = RefusingDatabase()

    def runner(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("binary was called")

    outcome = run_drill(config, database, runner=runner)
    assert outcome.status == "rot"
    assert outcome.error_step == "guard"
    assert outcome.deletions == ()
    assert "://" not in outcome.error_message


def test_passwords_and_urls_are_not_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="deck.restore_drill")
    config = _config(tmp_path)
    outcome = run_drill(config, MemoryDatabase())
    assert outcome.status == "ok"
    text = caplog.text
    assert PASSWORD not in text
    assert REPOSITORY not in text
    assert OK_URL not in text
    assert "db.example" not in text
    assert "user:pass" not in text
    assert "postgresql://" not in text


def test_live_test_database_matches_repo_head_when_configured() -> None:
    url = os.environ.get("DECK_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("DECK_TEST_DATABASE_URL is not set")
    deck_url = os.environ.get("DECK_DATABASE_URL")
    kb_url = os.environ.get("DECK_KB_DATABASE_URL")
    try:
        revision, counts = read_database_evidence(
            url,
            ("public.alembic_version",),
            deck_database_url=deck_url,
            deck_kb_database_url=kb_url,
        )
    except DrillError as error:
        if error.step == "guard":
            pytest.skip("DECK_TEST_DATABASE_URL did not pass the drill guard")
        pytest.fail(str(error))
    assert revision == repo_alembic_head()
    assert counts["public.alembic_version"] >= 1
