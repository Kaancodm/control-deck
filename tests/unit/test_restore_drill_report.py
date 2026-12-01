"""JSON and Markdown report for the restore drill. Data class stays local_only."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.privacy.scanner import scan_text
from scripts.deck_redaction_preview import load_rules
from scripts.deck_restore_drill import (
    REPORT_DATA_CLASS,
    DrillError,
    DrillOutcome,
    StepRecord,
    report_markdown,
    report_payload,
    run_drill,
    validate_report,
)
from tests.unit.test_restore_drill_flow import KB_URL, PROD_URL, MemoryDatabase, _config

DIRTY = "host 192.0.2.1 link https://drive.google.com/file/d/aaaaaaaaaa"


def _run(
    tmp_path: Path, *, target: str | None = None, dry_run: bool = False
) -> tuple[dict[str, object], str]:
    config = (
        _config(tmp_path, dry_run=dry_run) if target is None else _config(tmp_path, target=target)
    )
    outcome = run_drill(config, MemoryDatabase())
    payload = report_payload(outcome)
    return payload, report_markdown(payload)


def _sample() -> tuple[dict[str, object], str]:
    outcome = DrillOutcome(
        status="ok",
        steps=(StepRecord("guard", "ok", 1),),
        snapshot_id="0123456789ab",
        target="deck_drill_test",
        deletions=(),
        finished_at="2026-12-01T12:00:00Z",
        error_step="",
        error_message="",
    )
    payload = report_payload(outcome)
    return payload, report_markdown(payload)


def test_s3_patterns_flag_a_dirty_sample() -> None:
    rules = load_rules()
    assert rules
    assert any(rule.regex.search(DIRTY) for rule in rules)


@pytest.mark.parametrize("dry_run", [False, True])
def test_report_matches_schema_and_has_no_secrets(tmp_path: Path, dry_run: bool) -> None:
    payload, markdown = _run(tmp_path, dry_run=dry_run)
    validate_report(payload)
    rendered = json.dumps(payload) + "\n" + markdown
    assert payload["data_class"] == REPORT_DATA_CLASS == "local_only"
    assert payload["target"] == "deck_drill_test"
    assert "://" not in rendered
    assert "@" not in rendered
    assert "db.example" not in rendered
    assert "pass-fixture" not in rendered
    for rule in load_rules():
        assert rule.regex.search(rendered) is None, rule.id
    assert scan_text(rendered, source="restore-drill-report") == []
    if dry_run:
        assert payload["status"] == "dry_run"
        assert payload["snapshot_id"] == ""
    else:
        assert payload["status"] == "ok"
        assert payload["snapshot_id"] == "0123456789ab"
        assert [step["status"] for step in payload["steps"]] == ["ok", "ok", "ok", "ok", "ok"]


def test_failed_guard_report_has_no_target_url(tmp_path: Path) -> None:
    payload, markdown = _run(tmp_path, target="postgresql://user:pass@db.example/deck")
    assert payload["status"] == "rot"
    assert payload["target"] == ""
    assert payload["data_class"] == "local_only"
    rendered = json.dumps(payload) + "\n" + markdown
    assert "db.example" not in rendered
    assert "user:pass" not in rendered
    for rule in load_rules():
        assert rule.regex.search(rendered) is None, rule.id
    assert scan_text(rendered, source="restore-drill-report") == []


def test_missing_production_urls_are_warned_in_the_report(tmp_path: Path) -> None:
    cases = (
        (None, None, 2),
        ("", "  ", 2),
        (None, KB_URL, 1),
        (PROD_URL, None, 1),
        (PROD_URL, KB_URL, 0),
    )
    for deck_url, kb_url, expected in cases:
        config = replace(
            _config(tmp_path, dry_run=True),
            deck_database_url=deck_url,
            deck_kb_database_url=kb_url,
        )
        outcome = run_drill(config, None)
        payload = report_payload(outcome)
        markdown = report_markdown(payload)
        warnings = payload["warnings"]
        assert isinstance(warnings, list)
        assert len(warnings) == expected
        assert outcome.status == "dry_run"
        rendered = json.dumps(payload) + "\n" + markdown
        assert "://" not in rendered
        assert "db.example" not in rendered
        assert "user:pass" not in rendered
        if deck_url is None or not str(deck_url).strip():
            assert "DECK_DATABASE_URL fehlt, Produktionsvergleich entfaellt" in warnings
            assert "Warnung: DECK_DATABASE_URL fehlt, Produktionsvergleich entfaellt" in markdown
        else:
            assert all("DECK_DATABASE_URL" not in warning for warning in warnings)
        if kb_url is None or not str(kb_url).strip():
            assert "DECK_KB_DATABASE_URL fehlt, Produktionsvergleich entfaellt" in warnings
            assert "Warnung: DECK_KB_DATABASE_URL fehlt, Produktionsvergleich entfaellt" in markdown
        else:
            assert all("DECK_KB_DATABASE_URL" not in warning for warning in warnings)


def test_schema_rejects_a_host_and_extra_fields() -> None:
    payload, _markdown = _sample()
    leaked = dict(payload)
    leaked["host"] = "db.example"
    with pytest.raises(DrillError) as extra:
        validate_report(leaked)
    assert extra.value.step == "report"
    renamed = dict(payload)
    renamed["target"] = "db.example"
    with pytest.raises(DrillError):
        validate_report(renamed)
