"""Skill file and make restore-drill. restore-probe stays unchanged."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from scripts.deck_restore_drill import main

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / ".claude" / "commands" / "deck-restore-drill.md"
OK_URL = "postgresql://user:pass@db.example/deck_drill_test"
BAD_URL = "postgresql://user:pass@db.example/deck"


def _frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n")
    end = text.find("\n---\n", 4)
    assert end > 0
    keys: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, separator, value = line.partition(":")
        assert separator == ":"
        keys[key.strip()] = value.strip()
    return keys


def test_skill_matches_command_format() -> None:
    text = COMMAND.read_text(encoding="utf-8")
    keys = _frontmatter(text)
    assert set(keys) == {"description", "argument-hint"}
    assert keys["description"]
    assert keys["argument-hint"]
    assert "\u00df" not in text
    for phrase in (
        "## Schritte",
        "## Regeln",
        "## Ausgabe",
        "## Niemals",
        "make restore-drill",
        "DECK_DRILL_TARGET",
        "snapshots",
        "ls",
        "restore",
        "backup",
        "forget",
        "prune",
        "unlock",
        "check --repair",
        "local_only",
        "keine Server-Aenderung",
        "Niemals ein GO",
        "kein Force-Push",
    ):
        assert phrase in text
    assert all(line.strip() != "GO" for line in text.splitlines())


def test_makefile_adds_restore_drill_without_changing_restore_probe() -> None:
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert (
        "backup retention restore-probe:\n\tuv run python -m app.operations.main $@ $(ARGS)\n"
        in text
    )
    assert "restore-drill:\n\tuv run python scripts/deck_restore_drill.py $(ARGS)\n" in text
    assert "restore-probe restore-drill:" not in text


def test_main_without_test_target_aborts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DECK_DRILL_TARGET", BAD_URL)
    monkeypatch.delenv("DECK_DATABASE_URL", raising=False)
    monkeypatch.delenv("DECK_KB_DATABASE_URL", raising=False)
    assert main([]) == 1
    captured = capsys.readouterr()
    assert "db.example" not in captured.out
    assert "db.example" not in captured.err
    assert "user:pass" not in captured.out
    assert "user:pass" not in captured.err
    assert "local_only" in captured.out
    assert "rot" in captured.out


def test_main_without_a_target_aborts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DECK_DRILL_TARGET", raising=False)
    monkeypatch.delenv("DECK_DATABASE_URL", raising=False)
    monkeypatch.delenv("DECK_KB_DATABASE_URL", raising=False)
    assert main([]) == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "guard: missing target"


def test_main_dry_run_with_test_target_does_not_need_restic(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DECK_DRILL_TARGET", OK_URL)
    monkeypatch.delenv("DECK_DATABASE_URL", raising=False)
    monkeypatch.delenv("DECK_KB_DATABASE_URL", raising=False)
    monkeypatch.delenv("RESTIC_PASSWORD", raising=False)
    monkeypatch.delenv("RESTIC_REPOSITORY", raising=False)
    assert main(["--dry-run"]) == 0
    captured = capsys.readouterr()
    assert "dry_run" in captured.out
    assert "deck_drill_test" in captured.out
    assert "db.example" not in captured.out
    assert "user:pass" not in captured.out
    assert all(line.strip() != "GO" for line in captured.out.splitlines())


def test_make_restore_drill_without_test_target_aborts() -> None:
    path = os.environ.get("PATH", "/usr/bin:/bin")
    local_bin = "/home/ubuntu/.local/bin"
    if local_bin not in path.split(":"):
        path = local_bin + ":" + path
    env = {
        "PATH": path,
        "HOME": os.environ.get("HOME", "/home/ubuntu"),
        "DECK_DRILL_TARGET": BAD_URL,
    }
    result = subprocess.run(
        ["make", "restore-drill"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert "db.example" not in combined
    assert "user:pass" not in combined
