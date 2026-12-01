"""Frontmatter of Claude commands, PR evidence, the data class, redaction, and result review."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.schemas import DataClass, Policy, RequestedBy, TaskKind, TaskV1, Worker
from app.redaction.payload import LaneNotAllowedError, _check_lane
from app.redaction.placeholders import RedactionKind, format_placeholder
from scripts.deck_data_class_check import (
    NO_RELEASE_LINE,
    ClassReport,
    allowed_lanes,
)
from scripts.deck_data_class_check import (
    evaluate as evaluate_class,
)
from scripts.deck_pr_evidence import READY_LINE, EvidenceReport, evaluate
from scripts.deck_redaction_preview import (
    RELEASABLE_NO,
    RELEASABLE_YES,
    PreviewReport,
    load_rules,
)
from scripts.deck_redaction_preview import (
    evaluate as evaluate_preview,
)
from scripts.deck_result_review import (
    BACK_TO_PLANNER,
    FULFILLED,
    GAP_CLAIM,
    GAP_MISSING,
    GAP_NONE,
    GAP_NOT_IN_DIFF,
    GAP_RED,
    MISSED,
    PARTIAL,
    ReviewReport,
)
from scripts.deck_result_review import (
    evaluate as evaluate_review,
)

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = ROOT / ".claude" / "commands"
SCRIPT = ROOT / "scripts" / "deck_pr_evidence.py"
CLASS_SCRIPT = ROOT / "scripts" / "deck_data_class_check.py"
PREVIEW_SCRIPT = ROOT / "scripts" / "deck_redaction_preview.py"
REVIEW_SCRIPT = ROOT / "scripts" / "deck_result_review.py"
PATTERN_FILE = ROOT / "scripts" / "deck_redaction_patterns.toml"
FRONTMATTER_KEYS = {"description", "argument-hint"}
CLEAN = (
    "The module status is review and the version is 1.2. "
    "This note explains the change on its own without another document."
)

SHA = "a1b2c3d4e5f6789012345678abcdef9012345678"
OTHER = "fedcba09876543210fedcba09876543210fedcba"
HEAD_AT = "2026-11-28T12:00:00Z"
GO_AT = "2026-11-28T12:05:00Z"


def _ready() -> dict[str, Any]:
    return {
        "head_sha": SHA,
        "reviewed_sha": SHA,
        "head_committed_at": HEAD_AT,
        "checks": [
            {"name": "quality", "conclusion": "SUCCESS"},
            {"name": "rule-gate", "conclusion": "SUCCESS"},
        ],
        "comments": [
            {
                "id": "cmt-f1-gemini",
                "author": "reviewer-example",
                "body": f"Gemini-Gegencheck OK {SHA}",
                "created_at": "2026-11-28T12:01:00Z",
                "updated_at": "2026-11-28T12:01:00Z",
            },
            {
                "id": "cmt-f1-go",
                "author": "Kaancodm",
                "body": "GO",
                "created_at": GO_AT,
                "updated_at": GO_AT,
            },
        ],
        "pr_body": "Gemini-Gegencheck: PR-Kommentar cmt-f1-gemini",
    }


def _row(report: EvidenceReport, beleg: str) -> Any:
    for row in report.rows:
        if row.beleg == beleg:
            return row
    raise AssertionError(f"missing row {beleg}")


def _without_go(payload: dict[str, Any]) -> dict[str, Any]:
    payload["comments"] = [
        comment for comment in payload["comments"] if str(comment["body"]).strip() != "GO"
    ]
    return payload


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise AssertionError("missing opening frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise AssertionError("missing closing frontmatter")
    keys: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        key, separator, value = line.partition(":")
        if separator != ":":
            raise AssertionError(f"frontmatter line without colon: {line}")
        keys[key.strip()] = value.strip()
    return keys


def test_every_command_has_exact_frontmatter() -> None:
    paths = sorted(COMMANDS.glob("*.md"))
    assert paths
    for path in paths:
        keys = _frontmatter(path.read_text(encoding="utf-8"))
        assert set(keys) == FRONTMATTER_KEYS
        assert keys["description"]
        assert keys["argument-hint"]


def test_deck_pr_evidence_command_states_rules() -> None:
    text = (COMMANDS / "deck-pr-evidence.md").read_text(encoding="utf-8")
    for phrase in (
        "## Schritte",
        "## Regeln",
        "## Ausgabe",
        "## Niemals ein GO",
        "Gemini-Gegencheck OK",
        "bereit fuer GO-Anfrage",
        "nicht bereit:",
        "Kaancodm",
        "quality",
        "rule-gate",
        "Beleg | Status (da / fehlt / veraltet) | Quelle",
        "Niemals kommentieren",
        "niemals mergen",
        "scripts/deck_pr_evidence.py",
        "Label zaehlt nie",
        "HeadRefForcePushedEvent",
        "Commit-Datum",
        "Code-Pruefer OK",
        "updatedAt",
        "bearbeitet",
    ):
        assert phrase in text
    assert "\u00df" not in text


def test_f1_everything_present_is_ready() -> None:
    report = evaluate(_ready())
    assert [row.beleg for row in report.rows] == [
        "Head-Commit",
        "CI",
        "Code-Pruefer",
        "Gemini-Gegencheck",
        "Gemini-Kommentar-ID",
        "GO",
    ]
    assert all(row.status == "da" for row in report.rows)
    assert report.conclusion == READY_LINE
    assert all(line.strip() != "GO" for line in report.markdown().splitlines())


def test_e1_new_commit_is_stale_even_when_other_evidence_is_present() -> None:
    payload = _ready()
    payload["head_sha"] = OTHER
    payload["head_committed_at"] = "2026-11-28T09:00:00Z"
    payload["timelineItems"] = {
        "nodes": [
            {
                "__typename": "HeadRefForcePushedEvent",
                "createdAt": "2026-11-28T13:00:00Z",
                "afterCommit": {"oid": OTHER, "committedDate": "2026-11-28T09:00:00Z"},
            }
        ]
    }
    for comment in payload["comments"]:
        if str(comment["body"]).strip() == "GO":
            comment["created_at"] = "2026-11-28T13:05:00Z"
    report = evaluate(payload)
    assert _row(report, "Head-Commit").status == "veraltet"
    assert _row(report, "Code-Pruefer").status == "veraltet"
    assert _row(report, "CI").status == "da"
    assert _row(report, "Gemini-Gegencheck").status == "da"
    assert _row(report, "GO").status == "da"
    assert report.conclusion.startswith("nicht bereit:")
    assert "Head-Commit veraltet" in report.conclusion
    assert report.conclusion != READY_LINE


def test_e2_gemini_comment_missing() -> None:
    payload = _ready()
    payload["comments"] = [
        comment
        for comment in payload["comments"]
        if not str(comment["body"]).startswith("Gemini-Gegencheck OK")
    ]
    payload["pr_body"] = "kein Gegencheck"
    report = evaluate(payload)
    assert _row(report, "Gemini-Gegencheck").status == "fehlt"
    assert _row(report, "Gemini-Kommentar-ID").status == "fehlt"
    assert "Gemini-Gegencheck fehlt" in report.conclusion
    assert report.conclusion.startswith("nicht bereit:")


def test_e3_ci_red() -> None:
    payload = _ready()
    payload["checks"] = [
        {"name": "quality", "conclusion": "FAILURE"},
        {"name": "rule-gate", "conclusion": "SUCCESS"},
    ]
    report = evaluate(payload)
    ci = _row(report, "CI")
    assert ci.status == "fehlt"
    assert "FAILURE" in ci.quelle
    assert "CI fehlt" in report.conclusion
    assert report.conclusion.startswith("nicht bereit:")


def test_ci_pending_is_not_ready() -> None:
    payload = _ready()
    payload["checks"] = [{"name": "quality", "status": "IN_PROGRESS", "conclusion": None}]
    report = evaluate(payload)
    ci = _row(report, "CI")
    assert ci.status == "fehlt"
    assert "PENDING" in ci.quelle
    assert report.conclusion.startswith("nicht bereit:")


def test_rule_gate_red_is_not_ready() -> None:
    payload = _ready()
    payload["checks"] = [
        {"name": "quality", "conclusion": "SUCCESS"},
        {"name": "rule-gate", "conclusion": "FAILURE"},
    ]
    report = evaluate(payload)
    assert _row(report, "CI").status == "fehlt"
    assert "CI fehlt" in report.conclusion


def test_absent_rule_gate_does_not_block() -> None:
    payload = _ready()
    payload["checks"] = [{"name": "quality", "conclusion": "SUCCESS"}]
    report = evaluate(payload)
    assert _row(report, "CI").status == "da"
    assert "rule-gate" not in _row(report, "CI").quelle
    assert report.conclusion == READY_LINE


def test_go_from_other_author_does_not_count() -> None:
    payload = _without_go(_ready())
    payload["comments"].extend(
        [
            {
                "id": "cmt-other-go",
                "author": "other-user",
                "body": "GO",
                "created_at": GO_AT,
            },
            {
                "id": "cmt-lower-go",
                "author": "Kaancodm",
                "body": "go",
                "created_at": "2026-11-28T12:06:00Z",
            },
        ]
    )
    report = evaluate(payload)
    assert _row(report, "GO").status == "fehlt"
    assert "GO fehlt" in report.conclusion
    assert report.conclusion != READY_LINE


def test_go_label_does_not_count() -> None:
    payload = _without_go(_ready())
    payload["labels"] = ["GO"]
    report = evaluate(payload)
    assert _row(report, "GO").status == "fehlt"
    assert report.conclusion.startswith("nicht bereit:")


def test_go_before_review_anchor_does_not_count_without_server_arrival() -> None:
    same_time = _ready()
    for comment in same_time["comments"]:
        if str(comment["body"]).strip() == "GO":
            comment["created_at"] = "2026-11-28T12:01:00Z"
            comment["updated_at"] = "2026-11-28T12:01:00Z"
    equal = evaluate(same_time)
    assert _row(equal, "GO").status == "veraltet"
    assert "Review-Kommentar" in _row(equal, "GO").quelle

    before = _ready()
    for comment in before["comments"]:
        if str(comment["body"]).strip() == "GO":
            comment["created_at"] = "2026-11-28T11:00:00Z"
            comment["updated_at"] = "2026-11-28T11:00:00Z"
    report = evaluate(before)
    assert _row(report, "GO").status == "veraltet"
    assert report.conclusion.startswith("nicht bereit:")


def test_old_commit_date_does_not_keep_a_go_from_before_head_arrival() -> None:
    inner = _ready()
    inner["head_committed_at"] = "2026-11-28T10:00:00Z"
    inner["commits"] = [
        {
            "oid": SHA,
            "committedDate": "2026-11-28T10:00:00Z",
            "commit": {
                "author": {"date": "2026-11-28T09:00:00Z"},
                "committer": {"date": "2026-11-28T10:00:00Z"},
            },
        }
    ]
    inner["timelineItems"] = {
        "nodes": [
            {
                "__typename": "PullRequestCommit",
                "commit": {"oid": SHA, "committedDate": "2026-11-28T10:00:00Z"},
            },
            {
                "__typename": "HeadRefForcePushedEvent",
                "createdAt": "2026-11-28T13:00:00Z",
                "afterCommit": {"oid": SHA, "committedDate": "2026-11-28T10:00:00Z"},
            },
        ]
    }
    report = evaluate({"data": {"repository": {"pullRequest": inner}}})
    go_row = _row(report, "GO")
    assert go_row.status == "veraltet"
    assert "Ankunft" in go_row.quelle
    assert report.conclusion.startswith("nicht bereit:")
    assert report.conclusion != READY_LINE

    rest = _ready()
    rest["timeline"] = [
        {
            "event": "committed",
            "sha": SHA,
            "committer": {"date": "2026-11-28T10:00:00Z"},
        },
        {
            "event": "head_ref_force_pushed",
            "created_at": "2026-11-28T13:00:00Z",
            "commit_id": SHA,
        },
    ]
    rest_report = evaluate(rest)
    assert _row(rest_report, "GO").status == "veraltet"
    assert rest_report.conclusion.startswith("nicht bereit:")


def test_later_commit_date_does_not_invalidate_a_go_after_arrival() -> None:
    payload = _ready()
    payload["head_committed_at"] = "2026-11-28T18:00:00Z"
    payload["commits"] = [{"oid": SHA, "committedDate": "2026-11-28T18:00:00Z"}]
    payload["timelineItems"] = {
        "nodes": [
            {
                "__typename": "HeadRefForcePushedEvent",
                "createdAt": "2026-11-28T11:00:00Z",
                "afterCommit": {"oid": SHA, "committedDate": "2026-11-28T18:00:00Z"},
            }
        ]
    }
    report = evaluate(payload)
    assert _row(report, "GO").status == "da"
    assert report.conclusion == READY_LINE


def test_commit_date_is_ignored_when_the_review_anchor_is_earlier() -> None:
    payload = _ready()
    payload["head_committed_at"] = "2026-11-28T18:00:00Z"
    payload["commits"] = [{"oid": SHA, "committedDate": "2026-11-28T18:00:00Z"}]
    report = evaluate(payload)
    assert _row(report, "GO").status == "da"
    assert report.conclusion == READY_LINE


def test_go_lookalike_texts_do_not_count() -> None:
    for text in ("kein GO", "GOOD", "GO bitte"):
        payload = _without_go(_ready())
        payload["comments"].append(
            {
                "id": "cmt-lookalike",
                "author": "Kaancodm",
                "body": text,
                "created_at": GO_AT,
                "updated_at": GO_AT,
            }
        )
        report = evaluate(payload)
        assert _row(report, "GO").status == "fehlt", text
        assert report.conclusion.startswith("nicht bereit:")


def test_edited_go_comment_does_not_count() -> None:
    payload = _ready()
    payload["timelineItems"] = {
        "nodes": [
            {
                "__typename": "HeadRefForcePushedEvent",
                "createdAt": HEAD_AT,
                "afterCommit": {"oid": SHA},
            }
        ]
    }
    for comment in payload["comments"]:
        if str(comment["body"]).strip() == "GO":
            comment["created_at"] = GO_AT
            comment["updated_at"] = "2026-11-28T12:06:00Z"
    report = evaluate(payload)
    go_row = _row(report, "GO")
    assert go_row.status == "fehlt"
    assert "bearbeitet" in go_row.quelle
    assert report.conclusion.startswith("nicht bereit:")


def test_edited_gemini_comment_does_not_count() -> None:
    payload = _ready()
    payload["timelineItems"] = {
        "nodes": [
            {
                "__typename": "HeadRefForcePushedEvent",
                "createdAt": HEAD_AT,
                "afterCommit": {"oid": SHA},
            }
        ]
    }
    for comment in payload["comments"]:
        if str(comment["body"]).startswith("Gemini-Gegencheck OK"):
            comment["created_at"] = "2026-11-28T12:01:00Z"
            comment["updated_at"] = "2026-11-28T12:04:00Z"
    report = evaluate(payload)
    gemini = _row(report, "Gemini-Gegencheck")
    assert gemini.status == "fehlt"
    assert "bearbeitet" in gemini.quelle
    assert _row(report, "GO").status == "da"
    assert report.conclusion.startswith("nicht bereit:")


def test_gemini_comment_id_missing_from_body() -> None:
    payload = _ready()
    payload["pr_body"] = "Gegencheck ohne Nummer"
    report = evaluate(payload)
    assert _row(report, "Gemini-Gegencheck").status == "da"
    assert _row(report, "Gemini-Kommentar-ID").status == "fehlt"
    assert "Gemini-Kommentar-ID fehlt" in report.conclusion
    assert report.conclusion != READY_LINE


def test_gemini_ok_must_start_the_comment() -> None:
    payload = _ready()
    for comment in payload["comments"]:
        if str(comment["body"]).startswith("Gemini-Gegencheck OK"):
            comment["body"] = f"Hinweis\nGemini-Gegencheck OK {SHA}"
    report = evaluate(payload)
    assert _row(report, "Gemini-Gegencheck").status == "fehlt"
    assert report.conclusion.startswith("nicht bereit:")


def test_seven_character_prefix_matches_head() -> None:
    payload = _ready()
    payload["reviewed_sha"] = SHA[:7]
    for comment in payload["comments"]:
        if str(comment["id"]) == "cmt-f1-gemini":
            comment["body"] = f"Gemini-Gegencheck OK {SHA[:7]}"
    payload["timelineItems"] = {
        "nodes": [
            {
                "__typename": "HeadRefForcePushedEvent",
                "createdAt": HEAD_AT,
                "afterCommit": {"oid": SHA},
            }
        ]
    }
    report = evaluate(payload)
    assert _row(report, "Head-Commit").status == "da"
    assert _row(report, "Gemini-Gegencheck").status == "da"
    assert report.conclusion == READY_LINE


def test_six_character_prefix_is_stale() -> None:
    payload = _ready()
    payload["reviewed_sha"] = SHA[:6]
    report = evaluate(payload)
    assert _row(report, "Head-Commit").status == "veraltet"
    assert report.conclusion.startswith("nicht bereit:")


def test_gh_view_shape_maps_fields() -> None:
    payload = {
        "headRefOid": SHA,
        "reviewed_sha": SHA,
        "body": "Gemini-Gegencheck: PR-Kommentar 9001001",
        "statusCheckRollup": [
            {"name": "quality", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"context": "rule-gate", "state": "SUCCESS"},
        ],
        "commits": [{"oid": SHA, "committedDate": "2026-11-28T18:00:00Z"}],
        "timelineItems": {
            "nodes": [
                {
                    "__typename": "HeadRefForcePushedEvent",
                    "createdAt": HEAD_AT,
                    "afterCommit": {"oid": SHA, "committedDate": "2026-11-28T18:00:00Z"},
                }
            ]
        },
        "comments": [
            {
                "id": "IC_FAKE_9001001",
                "databaseId": 9001001,
                "author": {"login": "reviewer-example"},
                "body": f"Gemini-Gegencheck OK {SHA[:7]}",
                "createdAt": "2026-11-28T12:01:00Z",
            },
            {
                "id": "IC_FAKE_9001002",
                "databaseId": 9001002,
                "author": {"login": "Kaancodm"},
                "body": "\nGO\n",
                "createdAt": GO_AT,
            },
        ],
        "labels": [{"name": "needs-review"}],
    }
    report = evaluate(payload)
    assert report.conclusion == READY_LINE
    assert _row(report, "Gemini-Kommentar-ID").status == "da"
    assert "9001001" in _row(report, "Gemini-Kommentar-ID").quelle
    assert _row(report, "GO").status == "da"


def test_output_has_no_standalone_go_line() -> None:
    report = evaluate(_ready())
    for line in report.markdown().splitlines():
        assert line.strip() != "GO"
    assert report.markdown().splitlines()[-1] == READY_LINE


def test_cli_reads_a_file(tmp_path: Path) -> None:
    ready = _ready()
    reviewed = str(ready.pop("reviewed_sha"))
    path = tmp_path / "pr.json"
    path.write_text(json.dumps(ready), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--reviewed-sha", reviewed, "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert "Beleg | Status (da / fehlt / veraltet) | Quelle" in done.stdout
    assert done.stdout.splitlines()[-1] == READY_LINE

    ready["checks"] = [{"name": "quality", "conclusion": "FAILURE"}]
    red = tmp_path / "red.json"
    red.write_text(json.dumps(ready), encoding="utf-8")
    blocked = subprocess.run(
        [sys.executable, str(SCRIPT), "--reviewed-sha", reviewed, "--file", str(red)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert blocked.returncode == 1
    assert blocked.stdout.splitlines()[-1].startswith("nicht bereit:")

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    invalid = subprocess.run(
        [sys.executable, str(SCRIPT), "--reviewed-sha", reviewed, "--file", str(broken)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2
    assert invalid.stdout == ""


def test_evaluator_source_has_no_network_client() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    for banned in ("urllib", "httpx", "requests", "socket", "subprocess"):
        assert banned not in source


def _class_report(payload: dict[str, Any]) -> ClassReport:
    return evaluate_class(payload)


def _line(report: ClassReport, prefix: str) -> str:
    for line in report.markdown().splitlines():
        if line.startswith(prefix):
            return line
    raise AssertionError(f"missing line {prefix}")


def _probe_task(data_class: DataClass) -> TaskV1:
    return TaskV1(
        schema_version="task.v1",
        task_id=UUID("00000000-0000-4000-8000-000000000002"),
        parent_task_id=None,
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
        requested_by=RequestedBy.SYSTEM,
        kind=TaskKind.CLASSIFY,
        title="lane probe",
        instructions="probe",
        inputs=[],
        context_refs=[],
        data_class=data_class,
        policy=Policy(),
        acceptance=[],
        fallback_chain=[Worker.OLLAMA],
        labels={},
    )


def test_deck_data_class_check_command_states_rules() -> None:
    text = (COMMANDS / "deck-data-class-check.md").read_text(encoding="utf-8")
    for phrase in (
        "## Schritte",
        "## Regeln",
        "## Ausgabe",
        "## Niemals freigeben",
        "local_only",
        "cloud_redacted",
        "cloud_ok",
        "strengere Klasse",
        "Folgefrage",
        "scripts/deck_data_class_check.py",
        "_check_lane",
        "keine Lane-Tabelle",
        "ist nicht in der Zuordnung",
        "Niemals ein GO",
        "sendet nichts",
        "Niemals kommentieren",
        "niemals mergen",
        NO_RELEASE_LINE,
    ):
        assert phrase in text
    assert "\u00df" not in text


def test_f1_public_code_only_is_cloud_ok() -> None:
    report = _class_report(
        {
            "order": "Review the public code only.",
            "files": ["app/core/schemas.py"],
            "data_types": ["public code"],
        }
    )
    assert report.data_class == DataClass.CLOUD_OK
    assert report.error is None
    assert report.question is None
    assert [row.data_type for row in report.rows] == ["public code"]
    assert report.rows[0].data_class == DataClass.CLOUD_OK
    assert report.rows[0].reason
    assert report.lanes == allowed_lanes(DataClass.CLOUD_OK)
    assert _line(report, "Folgefrage: ") == "Folgefrage: keine"
    assert _line(report, "Klasse: ") == "Klasse: cloud_ok"
    assert NO_RELEASE_LINE in report.markdown()
    assert all(line.strip() != "GO" for line in report.markdown().splitlines())


def test_f2_person_names_or_logs_are_cloud_redacted() -> None:
    names = _class_report(
        {
            "order": "Summarize the person names.",
            "files": ["notes/people.txt"],
            "data_types": ["person names"],
        }
    )
    logs = _class_report(
        {
            "order": "Read the logs.",
            "files": ["logs/app.log"],
            "data_types": ["logs"],
        }
    )
    for report in (names, logs):
        assert report.data_class == DataClass.CLOUD_REDACTED
        assert report.error is None
        assert report.question is None
        assert report.lanes == allowed_lanes(DataClass.CLOUD_REDACTED)
        assert all(row.data_class == DataClass.CLOUD_REDACTED for row in report.rows)
        assert all(row.reason for row in report.rows)
        assert _line(report, "Folgefrage: ") == "Folgefrage: keine"
    assert any(row.data_type == "person names" for row in names.rows)
    assert any(row.data_type == "logs" for row in logs.rows)
    assert any(row.data_type == "logs/app.log" for row in logs.rows)


def test_f3_secrets_or_credentials_are_local_only() -> None:
    secrets = _class_report(
        {
            "order": "Rotate the secrets.",
            "files": ["config/credentials.env"],
            "data_types": ["secrets"],
        }
    )
    credentials = _class_report(
        {
            "order": "Replace the credentials.",
            "data_types": ["credentials"],
        }
    )
    for report in (secrets, credentials):
        assert report.data_class == DataClass.LOCAL_ONLY
        assert report.error is None
        assert report.question is None
        assert report.lanes == allowed_lanes(DataClass.LOCAL_ONLY)
        assert report.lanes == ("ollama",)
        assert all(row.data_class == DataClass.LOCAL_ONLY for row in report.rows)
        assert all(row.reason for row in report.rows)
    assert any(row.data_type == "secrets" for row in secrets.rows)
    assert any(row.data_type == "credentials" for row in credentials.rows)


def test_e1_contradictory_input_uses_the_stricter_class_and_a_question() -> None:
    mixed = _class_report(
        {
            "order": "Publish the public code and the credentials.",
            "data_types": ["public code", "credentials"],
        }
    )
    assert mixed.data_class == DataClass.LOCAL_ONLY
    assert mixed.question is not None
    assert mixed.question.endswith("?")
    assert "strengere Klasse local_only" in mixed.question
    assert _line(mixed, "Folgefrage: ").startswith("Folgefrage: ")
    assert _line(mixed, "Folgefrage: ") != "Folgefrage: keine"
    assert {row.data_class for row in mixed.rows} == {
        DataClass.CLOUD_OK,
        DataClass.LOCAL_ONLY,
    }

    names = _class_report(
        {
            "order": "The public code mentions person names.",
            "data_types": ["public code", "person names"],
        }
    )
    assert names.data_class == DataClass.CLOUD_REDACTED
    assert names.question is not None
    assert names.question.endswith("?")
    assert "strengere Klasse cloud_redacted" in names.question
    assert names.lanes == allowed_lanes(DataClass.CLOUD_REDACTED)


def test_e2_lane_not_in_the_mapping_is_an_error() -> None:
    unknown = _class_report(
        {
            "order": "Review the public code.",
            "data_types": ["public code"],
            "lanes": ["gpt"],
        }
    )
    assert unknown.error is not None
    assert 'Lane "gpt" ist nicht in der Zuordnung.' in unknown.error
    assert unknown.markdown().splitlines()[0] == unknown.error
    assert unknown.data_class == DataClass.CLOUD_OK
    assert "gpt" not in unknown.lanes

    rejected = _class_report(
        {
            "order": "Rotate the secrets.",
            "data_types": ["secrets"],
            "lanes": ["claude"],
        }
    )
    assert rejected.data_class == DataClass.LOCAL_ONLY
    assert rejected.error is not None
    assert 'Lane "claude" ist nicht in der Zuordnung.' in rejected.error
    assert rejected.lanes == ("ollama",)
    assert "claude" not in rejected.lanes


def test_unknown_data_type_uses_the_stricter_class_and_a_question() -> None:
    report = _class_report({"order": "Look at this file.", "data_types": ["widget"]})
    assert report.data_class == DataClass.LOCAL_ONLY
    assert report.question is not None
    assert report.question.endswith("?")
    assert report.lanes == ("ollama",)
    assert report.rows[0].uncertain is True


def test_unspecified_order_is_local_only_with_a_question() -> None:
    report = _class_report({"order": "Look at this file.", "files": ["app/core/schemas.py"]})
    assert report.data_class == DataClass.LOCAL_ONLY
    assert report.question is not None
    assert report.rows[0].data_type == "Auftrag"


def test_allowed_lanes_follow_check_lane() -> None:
    for data_class in DataClass:
        reported = allowed_lanes(data_class)
        task = _probe_task(data_class)
        expected: list[str] = []
        for worker in Worker:
            try:
                _check_lane(task, worker)
            except LaneNotAllowedError:
                assert worker.value not in reported
            else:
                expected.append(worker.value)
        assert reported == tuple(expected)
    source = CLASS_SCRIPT.read_text(encoding="utf-8")
    assert "_check_lane" in source
    for lane in ("ollama", "claude", "codex"):
        assert lane not in source
    assert '("ollama", "claude", "codex")' not in source


def test_scanner_email_with_public_code_is_the_stricter_class() -> None:
    report = _class_report(
        {
            "order": "The public code mentions user@example.com in a comment.",
            "data_types": ["public code"],
        }
    )
    assert report.data_class == DataClass.CLOUD_REDACTED
    assert report.question is not None
    assert "user@example.com" not in report.markdown()
    assert any(row.data_type == "scanner email" for row in report.rows)


def test_class_check_cli_and_lane_error(tmp_path: Path) -> None:
    path = tmp_path / "order.json"
    path.write_text(
        json.dumps({"order": "Review the public code.", "data_types": ["public code"]}),
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, str(CLASS_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert "Klasse: cloud_ok" in done.stdout
    assert done.stdout.splitlines()[-1].startswith("Zuordnung: abgeleitet aus")
    assert NO_RELEASE_LINE in done.stdout

    path.write_text(
        json.dumps(
            {
                "order": "Review the public code.",
                "data_types": ["public code"],
                "lanes": ["gpt"],
            }
        ),
        encoding="utf-8",
    )
    blocked = subprocess.run(
        [sys.executable, str(CLASS_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert blocked.returncode == 1
    assert blocked.stdout.splitlines()[0] == 'Fehler: Lane "gpt" ist nicht in der Zuordnung.'

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    invalid = subprocess.run(
        [sys.executable, str(CLASS_SCRIPT), "--file", str(broken)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "invalid JSON" in invalid.stderr


def test_class_check_source_does_not_release() -> None:
    source = CLASS_SCRIPT.read_text(encoding="utf-8")
    for banned in ("urllib", "httpx", "requests", "socket", "subprocess", "write_text"):
        assert banned not in source
    report = _class_report({"data_types": ["public code"]})
    for line in report.markdown().splitlines():
        assert line.strip() != "GO"


def _preview(payload: dict[str, Any]) -> PreviewReport:
    return evaluate_preview(payload)


def _rules(report: PreviewReport) -> set[str]:
    return {item.rule for item in report.findings}


def test_deck_redaction_preview_command_states_rules() -> None:
    text = (COMMANDS / "deck-redaction-preview.md").read_text(encoding="utf-8")
    for phrase in (
        "## Schritte",
        "## Regeln",
        "## Ausgabe",
        "## Niemals senden",
        "local_only",
        "cloud_redacted",
        "cloud_ok",
        "keine Cloud-Freigabe",
        RELEASABLE_YES,
        RELEASABLE_NO,
        "scripts/deck_redaction_preview.py",
        "scripts/deck_redaction_patterns.toml",
        "scan_text",
        "app/privacy/scanner.py",
        "app.redaction.placeholders",
        "Im Zweifel",
        "sendet nichts",
        "Niemals ein GO",
        "Niemals kommentieren",
        "niemals mergen",
        "Kein Zugriff auf Produktion",
        "flagged",
        ".gitleaks.toml",
    ):
        assert phrase in text
    assert "\u00df" not in text


def test_preview_uses_the_data_class_enum() -> None:
    from scripts.deck_data_class_check import DataClass as CheckClass
    from scripts.deck_redaction_preview import DataClass as PreviewClass

    assert PreviewClass is DataClass is CheckClass
    source = PREVIEW_SCRIPT.read_text(encoding="utf-8")
    assert "class DataClass" not in source
    assert "local_only =" not in source


def test_f1_clean_text_is_releasable() -> None:
    for data_class in ("cloud_ok", "cloud_redacted"):
        report = _preview({"text": CLEAN, "data_class": data_class})
        assert report.findings == ()
        assert report.aborted is False
        assert report.releasable is True
        assert report.markdown().splitlines()[-1] == RELEASABLE_YES
        assert "flagged" not in report.markdown()
        assert all(line.strip() != "GO" for line in report.markdown().splitlines())
        assert f"Klasse: {data_class}" in report.markdown()


def test_e1_leftover_email_is_not_releasable() -> None:
    report = _preview(
        {
            "data_class": "cloud_ok",
            "text": CLEAN + " Contact user@example.com for the public note.",
        }
    )
    assert report.releasable is False
    assert "scanner:email" in _rules(report)
    assert report.markdown().splitlines()[-1] == RELEASABLE_NO
    assert "user@example.com" not in report.markdown()
    assert "flagged" in report.markdown()


def test_e2_placeholder_values_must_be_consistent() -> None:
    two_values = _preview(
        {
            "data_class": "cloud_redacted",
            "text": CLEAN,
            "placeholders": [
                {"placeholder": "[[TERM_1]]", "value": "alpha-value"},
                {"placeholder": "[[TERM_1]]", "value": "beta-value"},
            ],
        }
    )
    assert "placeholder-two-values" in _rules(two_values)
    assert two_values.releasable is False
    assert "alpha-value" not in two_values.markdown()
    assert "beta-value" not in two_values.markdown()

    two_tokens = _preview(
        {
            "data_class": "cloud_redacted",
            "text": CLEAN,
            "placeholders": [
                {"placeholder": "[[TERM_1]]", "description": "same-hidden-value"},
                {"placeholder": "[[TERM_2]]", "description": "Same-Hidden-Value"},
            ],
        }
    )
    assert "placeholder-two-tokens" in _rules(two_tokens)
    assert two_tokens.releasable is False
    assert "same-hidden-value" not in two_tokens.markdown()
    assert "Same-Hidden-Value" not in two_tokens.markdown()


def test_e3_local_only_aborts_without_further_checks() -> None:
    report = _preview(
        {
            "data_class": " local_only ",
            "text": "user@example.com 192.0.2.1 [[TERM_1]]",
            "placeholders": "not-a-list",
        }
    )
    assert report.aborted is True
    assert report.data_class is DataClass.LOCAL_ONLY
    assert report.findings == ()
    assert report.releasable is False
    assert report.markdown().splitlines() == [
        "keine Cloud-Freigabe",
        "Klasse: local_only",
        "Dieser Check sendet nichts und gibt kein GO.",
        RELEASABLE_NO,
    ]
    assert "user@example.com" not in report.markdown()
    assert "192.0.2.1" not in report.markdown()
    assert "flagged" not in report.markdown()


def test_e4_placeholder_missing_from_the_list() -> None:
    token = format_placeholder(UUID("00000000-0000-4000-8000-0000000000aa"), RedactionKind.TERM, 1)
    report = _preview(
        {
            "data_class": "cloud_redacted",
            "text": CLEAN + " " + token,
            "placeholders": [{"placeholder": "[[TERM_1]]", "value": "hidden-term"}],
        }
    )
    assert "placeholder-missing-from-list" in _rules(report)
    assert report.releasable is False
    assert token not in report.markdown()
    assert "hidden-term" not in report.markdown()


def test_listed_placeholder_stays_releasable() -> None:
    token = format_placeholder(UUID("00000000-0000-4000-8000-0000000000aa"), RedactionKind.TERM, 1)
    report = _preview(
        {
            "data_class": "cloud_redacted",
            "text": CLEAN + " " + token,
            "placeholders": {token: "hidden-term"},
        }
    )
    assert report.findings == ()
    assert report.releasable is True
    assert report.markdown().splitlines()[-1] == RELEASABLE_YES


def test_documentation_ip_comes_from_the_pattern_file() -> None:
    assert "leftover-ipv4" in {rule.id for rule in load_rules()}
    report = _preview(
        {
            "data_class": "cloud_ok",
            "text": CLEAN + " Address 192.0.2.1 stays in the note.",
        }
    )
    assert "leftover-ipv4" in _rules(report)
    assert "scanner:internal_address" not in _rules(report)
    assert report.releasable is False
    assert "192.0.2.1" not in report.markdown()


def test_drive_link_and_doc_id_are_leftovers() -> None:
    drive = _preview(
        {
            "data_class": "cloud_ok",
            "text": CLEAN + " See https://drive.google.com/file/d/fake-preview-doc for nothing.",
        }
    )
    assert "leftover-drive-link" in _rules(drive)
    assert drive.releasable is False
    assert "drive.google.com" not in drive.markdown()

    document = _preview(
        {
            "data_class": "cloud_ok",
            "text": CLEAN + " doc id: FAKEPREVIEWDOCID0001 is not a link.",
        }
    )
    assert "leftover-doc-id" in _rules(document)
    assert "FAKEPREVIEWDOCID0001" not in document.markdown()


def test_labeled_name_is_a_leftover_and_stopwords_are_not() -> None:
    named = _preview({"data_class": "cloud_ok", "text": CLEAN + " Name: Alex Example."})
    assert "leftover-person-name-label" in _rules(named)
    assert named.releasable is False
    assert "Alex" not in named.markdown()

    titled = _preview(
        {
            "data_class": "cloud_ok",
            "text": (
                "Status Review is version 1.2 and this note explains the change "
                "on its own without another document."
            ),
        }
    )
    assert all(not rule.startswith("leftover-person-name") for rule in _rules(titled))
    assert titled.releasable is True


def test_scanner_secret_blocks_release() -> None:
    secret = "pass" + "word = " + ("n" * 12)
    report = _preview({"data_class": "cloud_ok", "text": CLEAN + " " + secret})
    assert "scanner:credential_assignment" in _rules(report)
    assert report.releasable is False
    assert "n" * 12 not in report.markdown()


def test_short_text_is_not_understandable() -> None:
    report = _preview({"data_class": "cloud_ok", "text": "Status review version 1.2 today."})
    assert "context-not-understandable" in _rules(report)
    assert report.releasable is False


def test_pattern_file_is_the_only_added_regex_source() -> None:
    source = PREVIEW_SCRIPT.read_text(encoding="utf-8")
    toml = PATTERN_FILE.read_text(encoding="utf-8")
    rules = load_rules()
    assert "tomllib" in source
    assert "deck_redaction_patterns.toml" in source
    assert "scan_text" in source
    assert "[[rules]]" in toml
    assert rules
    assert all(rule.id.startswith("leftover-") for rule in rules)
    assert all("email" not in rule.id for rule in rules)
    for rule in rules:
        assert rule.regex.pattern not in source
        assert rule.id
        assert rule.regex.pattern


def test_unknown_data_class_is_invalid_input() -> None:
    try:
        _preview({"text": CLEAN, "data_class": "public"})
    except ValueError as exc:
        assert str(exc) == "data_class is not a known class"
        assert "public" not in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_redaction_preview_cli(tmp_path: Path) -> None:
    path = tmp_path / "preview.json"
    path.write_text(
        json.dumps({"text": CLEAN, "data_class": "cloud_ok"}),
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, str(PREVIEW_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert done.stdout.splitlines()[-1] == RELEASABLE_YES

    path.write_text(
        json.dumps({"text": CLEAN + " user@example.com", "data_class": "cloud_redacted"}),
        encoding="utf-8",
    )
    blocked = subprocess.run(
        [sys.executable, str(PREVIEW_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert blocked.returncode == 1
    assert blocked.stdout.splitlines()[0] == "Klasse: cloud_redacted"
    assert blocked.stdout.splitlines()[-1] == RELEASABLE_NO
    assert "user@example.com" not in blocked.stdout

    path.write_text(
        json.dumps({"text": "user@example.com", "data_class": "local_only"}),
        encoding="utf-8",
    )
    aborted = subprocess.run(
        [sys.executable, str(PREVIEW_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert aborted.returncode == 1
    assert aborted.stdout.splitlines()[0] == "keine Cloud-Freigabe"
    assert "user@example.com" not in aborted.stdout

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    invalid = subprocess.run(
        [sys.executable, str(PREVIEW_SCRIPT), "--file", str(broken)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "invalid JSON" in invalid.stderr


def test_redaction_preview_source_does_not_send() -> None:
    source = PREVIEW_SCRIPT.read_text(encoding="utf-8")
    for banned in ("urllib", "httpx", "requests", "socket", "subprocess", "write_text"):
        assert banned not in source
    report = _preview({"text": CLEAN, "data_class": "cloud_ok"})
    for line in report.markdown().splitlines():
        assert line.strip() != "GO"


def test_doubt_phrase_and_missing_state_are_context_gaps() -> None:
    """S3: `_DOUBT` and `_STATE` decide context, including on a long note."""
    source = PREVIEW_SCRIPT.read_text(encoding="utf-8")
    assert "_DOUBT" in source
    assert "_STATE" in source
    long_no_state = (
        "The module explains the change on its own without another document "
        "and the reader can follow the note."
    )
    missing_state = _preview({"text": long_no_state, "data_class": "cloud_ok"})
    assert "context-no-state" in _rules(missing_state)
    assert "context-not-understandable" not in _rules(missing_state)
    assert missing_state.releasable is False

    for phrase in ("see original", "tbd", "???"):
        doubted = _preview(
            {"text": f"{CLEAN} {phrase} stays in the note.", "data_class": "cloud_ok"}
        )
        assert "context-not-understandable" in _rules(doubted)
        assert "context-no-state" not in _rules(doubted)
        assert doubted.releasable is False


_REVIEW_GOAL = "Der Auftrag ist erfuellt, wenn jedes Kriterium einen Beleg hat."
_LINT = "make lint"
_PYTEST = "uv run pytest tests/unit/test_demo.py -q"
_GREP = "grep -n STATUS app/demo.py"
_REVIEW_DIFF = """diff --git a/app/demo.py b/app/demo.py
--- a/app/demo.py
+++ b/app/demo.py
@@ -1,2 +1,4 @@
 line
+STATUS = "review"
+other
 line
"""


def _review_order(*rows: tuple[str, str]) -> str:
    body = [
        "# Bauauftrag demo",
        "",
        "## Ziel",
        "",
        _REVIEW_GOAL,
        "",
        "## Abnahme (ausfuehrbare Befehle)",
        "",
        "| Befehl | Erwartet |",
        "| --- | --- |",
    ]
    body.extend(f"| `{command}` | {expected} |" for command, expected in rows)
    body.append("")
    return "\n".join(body)


def _review(payload: dict[str, Any]) -> ReviewReport:
    return evaluate_review(payload)


def _review_row(report: ReviewReport, command: str) -> Any:
    for row in report.rows:
        if row.command == command:
            return row
    raise AssertionError(command)


def _verdict_lines(report: ReviewReport) -> list[str]:
    return [line for line in report.markdown().splitlines() if line in {FULFILLED, PARTIAL, MISSED}]


def test_deck_result_review_command_states_rules() -> None:
    text = (COMMANDS / "deck-result-review.md").read_text(encoding="utf-8")
    for phrase in (
        "## Schritte",
        "## Regeln",
        "## Ausgabe",
        "## Niemals mergen",
        "plan-ticket",
        "tasks/TEMPLATE.md",
        "## Ziel",
        "Abnahme",
        "Befehl",
        "Erwartet",
        "Kriterium | Beleg (Datei/Zeile/Log) | Luecke",
        FULFILLED,
        PARTIAL,
        MISSED,
        BACK_TO_PLANNER,
        GAP_CLAIM,
        GAP_RED,
        "scripts/deck_result_review.py",
        "/code-review",
        "Niemals ein GO",
        "Kein Zugriff auf Produktion",
        "Kein Auto-Merge",
        "kein Force-Push",
        "Jedes Kriterium ergibt genau eine Zeile",
    ):
        assert phrase in text
    assert "\u00df" not in text


def test_f1_every_criterion_with_evidence_is_fulfilled() -> None:
    report = _review(
        {
            "order": _review_order((_LINT, "exit 0"), (_GREP, "Zeile vorhanden")),
            "diff": _REVIEW_DIFF,
            "report": f"{_GREP} erwartet Zeile vorhanden, belegt in app/demo.py:2.",
            "test_log": f"{_LINT}\nexit 0\n",
        }
    )
    assert [row.command for row in report.rows] == [_LINT, _GREP]
    assert len(report.rows) == 2
    lint = _review_row(report, _LINT)
    grep = _review_row(report, _GREP)
    assert lint.evidence == "Log:2"
    assert lint.gap == GAP_NONE
    assert grep.evidence == "app/demo.py:2"
    assert grep.gap == GAP_NONE
    assert report.log_red is False
    assert report.verdict == FULFILLED
    assert _verdict_lines(report) == [FULFILLED]
    rendered = report.markdown()
    assert f"Ziel: {_REVIEW_GOAL}" in rendered
    assert "| Kriterium | Beleg (Datei/Zeile/Log) | Luecke |" in rendered
    assert rendered.splitlines()[-1] == "Dieser Check merget nicht, gibt kein GO und sendet nichts."
    assert all(line.strip() != "GO" for line in rendered.splitlines())
    assert "Testlog: rot" not in rendered


def test_e1_claim_without_evidence_is_partial() -> None:
    report = _review(
        {
            "order": _review_order((_LINT, "exit 0"), (_PYTEST, "2 passed")),
            "diff": "",
            "report": f"{_PYTEST} ist erfuellt.",
            "test_log": f"$ {_LINT}\nexit 0\n",
        }
    )
    assert [row.command for row in report.rows] == [_LINT, _PYTEST]
    assert _review_row(report, _LINT).gap == GAP_NONE
    assert _review_row(report, _LINT).evidence == "Log:2"
    claimed = _review_row(report, _PYTEST)
    assert claimed.evidence == "fehlt"
    assert claimed.gap == GAP_CLAIM
    assert report.log_red is False
    assert report.verdict == PARTIAL
    assert _verdict_lines(report) == [PARTIAL]
    assert GAP_CLAIM in report.markdown()


def test_e2_order_without_acceptance_criteria_returns_to_planner() -> None:
    orders = [
        "# Bauauftrag\n\n## Ziel\n\nEin Ziel ohne Abnahme.\n",
        (
            "# Bauauftrag\n\n## Ziel\n\nEin Ziel.\n\n"
            "## Abnahme (ausfuehrbare Befehle)\n\n"
            "Erwartet: make lint endet mit exit 0.\n\n"
            "```bash\nmake lint\n```\n"
        ),
        (
            "# Bauauftrag\n\n## Ziel\n\nEin Ziel.\n\n"
            "## Abnahme (ausfuehrbare Befehle)\n\n"
            "| Befehl | Erwartet |\n| --- | --- |\n"
        ),
    ]
    for order in orders:
        try:
            _review({"order": order, "diff": "", "report": "", "test_log": ""})
        except ValueError as exc:
            assert str(exc) == BACK_TO_PLANNER
        else:
            raise AssertionError("expected ValueError")


def test_e3_red_test_log_is_not_fulfilled() -> None:
    report = _review(
        {
            "order": _review_order((_PYTEST, "2 passed")),
            "diff": "",
            "report": "",
            "test_log": f"{_PYTEST}\n1 failed, 1 passed\n",
        }
    )
    assert len(report.rows) == 1
    row = report.rows[0]
    assert row.command == _PYTEST
    assert row.evidence == "Log:2"
    assert row.gap == GAP_RED
    assert report.log_red is True
    assert report.verdict == MISSED
    assert _verdict_lines(report) == [MISSED]
    rendered = report.markdown()
    assert "Testlog: rot" in rendered
    assert "1 failed" not in rendered
    assert all(line.strip() != "GO" for line in rendered.splitlines())


def test_result_review_cli(tmp_path: Path) -> None:
    path = tmp_path / "ergebnis.json"
    path.write_text(
        json.dumps(
            {
                "order": _review_order((_LINT, "exit 0")),
                "diff": "",
                "report": "",
                "test_log": f"{_LINT}\nexit 0\n",
            }
        ),
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, str(REVIEW_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    assert FULFILLED in done.stdout.splitlines()

    path.write_text(
        json.dumps({"order": "# Bauauftrag\n\n## Ziel\n\nNur ein Ziel.\n"}),
        encoding="utf-8",
    )
    planner = subprocess.run(
        [sys.executable, str(REVIEW_SCRIPT), "--file", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert planner.returncode == 2
    assert planner.stdout == ""
    assert planner.stderr.strip() == BACK_TO_PLANNER

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    invalid = subprocess.run(
        [sys.executable, str(REVIEW_SCRIPT), "--file", str(broken)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "invalid JSON" in invalid.stderr


def test_result_review_source_does_not_act() -> None:
    source = REVIEW_SCRIPT.read_text(encoding="utf-8")
    for banned in ("urllib", "httpx", "requests", "socket", "subprocess", "write_text"):
        assert banned not in source
    report = _review(
        {
            "order": _review_order((_LINT, "exit 0")),
            "test_log": f"{_LINT}\nexit 0\n",
        }
    )
    for line in report.markdown().splitlines():
        assert line.strip() != "GO"


def test_table_row_keeps_escaped_pipe_and_pipe_in_code() -> None:
    order = _review_order(("cmd1 \\| cmd2", "exit 0"), ("a | b", "exit 0"))
    report = _review({"order": order, "diff": "", "report": "", "test_log": ""})
    assert [row.command for row in report.rows] == ["cmd1 | cmd2", "a | b"]
    assert [row.expected for row in report.rows] == ["exit 0", "exit 0"]


def test_acceptance_ignores_fences_and_later_tables() -> None:
    fenced = (
        "# Bauauftrag\n\n## Ziel\n\nEin Ziel.\n\n"
        "## Abnahme (ausfuehrbare Befehle)\n\n"
        "```bash\n"
        "| Befehl | Erwartet |\n"
        "| `from-fence` | exit 0 |\n"
        "```\n\n"
        "| Befehl | Erwartet |\n"
        "| --- | --- |\n"
        "| `make lint` | exit 0 |\n\n"
        "| Befehl | Erwartet |\n"
        "| --- | --- |\n"
        "| `make test` | exit 0 |\n"
    )
    report = _review(
        {
            "order": fenced,
            "diff": "",
            "report": "",
            "test_log": "make lint\nexit 0\n",
        }
    )
    assert [row.command for row in report.rows] == ["make lint"]
    assert report.rows[0].gap == GAP_NONE

    later_only = (
        "# Bauauftrag\n\n## Ziel\n\nEin Ziel.\n\n"
        "## Abnahme (ausfuehrbare Befehle)\n\n"
        "| Befehl | Erwartet |\n"
        "| --- | --- |\n\n"
        "| Befehl | Erwartet |\n"
        "| --- | --- |\n"
        "| `make test` | exit 0 |\n"
    )
    try:
        _review({"order": later_only, "diff": "", "report": "", "test_log": ""})
    except ValueError as exc:
        assert str(exc) == BACK_TO_PLANNER
    else:
        raise AssertionError("expected ValueError")


def test_file_citation_allows_plain_names_dotfiles_and_long_endings() -> None:
    cases = (
        ("Makefile", 12),
        ("Dockerfile", 8),
        (".gitignore", 5),
        ("foo/.gitattributes", 3),
    )
    for path, line in cases:
        command = f"grep -n MARK {path}"
        previous = max(line - 1, 0)
        diff = (
            f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n"
            f"+++ b/{path}\n"
            f"@@ -{previous},0 +{line},1 @@\n"
            "+MARK\n"
        )
        report = _review(
            {
                "order": _review_order((command, "Zeile vorhanden")),
                "diff": diff,
                "report": (f"{command} erwartet Zeile vorhanden, belegt in {path}:{line}."),
                "test_log": "",
            }
        )
        row = report.rows[0]
        assert row.evidence == f"{path}:{line}", path
        assert row.gap == GAP_NONE, path
        assert report.verdict == FULFILLED, path


def test_clean_cell_strips_multiple_code_spans() -> None:
    order = _review_order((_LINT, "`erfuellt` oder `teilweise`"))
    report = _review(
        {
            "order": order,
            "diff": "",
            "report": "",
            "test_log": f"{_LINT}\nerfuellt oder teilweise\n",
        }
    )
    row = report.rows[0]
    assert row.command == _LINT
    assert row.expected == "erfuellt oder teilweise"
    assert "`" not in row.expected
    assert row.gap == GAP_NONE
    assert report.verdict == FULFILLED


def test_negated_fulfilment_is_not_a_claim() -> None:
    report = _review(
        {
            "order": _review_order((_LINT, "exit 0"), (_PYTEST, "2 passed")),
            "diff": "",
            "report": f"{_PYTEST} ist nicht erfuellt und nicht bestanden.",
            "test_log": f"{_LINT}\nexit 0\n",
        }
    )
    assert _review_row(report, _LINT).gap == GAP_NONE
    claimed = _review_row(report, _PYTEST)
    assert claimed.gap == GAP_MISSING
    assert claimed.gap != GAP_CLAIM
    assert report.verdict == PARTIAL


def test_success_word_alone_is_not_a_claim() -> None:
    report = _review(
        {
            "order": _review_order((_PYTEST, "2 passed")),
            "diff": "",
            "report": f"{_PYTEST} success",
            "test_log": "",
        }
    )
    assert report.rows[0].gap == GAP_MISSING
    assert report.rows[0].gap != GAP_CLAIM


def test_red_markers_include_errors_and_exit_code_colon() -> None:
    markers = ("=== ERRORS ===", "2 errors", "1 error", "1 error(s)", "exit code: 1")
    for marker in markers:
        report = _review(
            {
                "order": _review_order((_PYTEST, "2 passed")),
                "diff": "",
                "report": "",
                "test_log": f"{_PYTEST}\n{marker}\n",
            }
        )
        assert report.log_red is True, marker
        assert report.rows[0].gap == GAP_RED, marker
        assert report.rows[0].evidence == "Log:2", marker
        assert report.verdict == MISSED, marker


def test_domain_failed_login_line_is_not_red() -> None:
    report = _review(
        {
            "order": _review_order((_LINT, "exit 0")),
            "diff": "",
            "report": "",
            "test_log": f"{_LINT}\nexit 0\nTested 1 failed login: ok\n",
        }
    )
    assert report.log_red is False
    assert report.rows[0].gap == GAP_NONE
    assert report.rows[0].evidence == "Log:2"
    assert report.verdict == FULFILLED
    assert "Testlog: rot" not in report.markdown()


def test_citation_missing_from_diff_is_a_gap() -> None:
    report = _review(
        {
            "order": _review_order((_GREP, "Zeile vorhanden")),
            "diff": _REVIEW_DIFF,
            "report": f"{_GREP} erwartet Zeile vorhanden, belegt in app/missing.py:9.",
            "test_log": "",
        }
    )
    row = report.rows[0]
    assert row.evidence == "app/missing.py:9"
    assert row.gap == GAP_NOT_IN_DIFF
    assert GAP_NOT_IN_DIFF in report.markdown()
    assert report.verdict == MISSED
