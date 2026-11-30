"""Frontmatter of Claude commands, the PR evidence check, and the data-class check."""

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
from scripts.deck_data_class_check import (
    NO_RELEASE_LINE,
    ClassReport,
    allowed_lanes,
)
from scripts.deck_data_class_check import (
    evaluate as evaluate_class,
)
from scripts.deck_pr_evidence import READY_LINE, EvidenceReport, evaluate

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = ROOT / ".claude" / "commands"
SCRIPT = ROOT / "scripts" / "deck_pr_evidence.py"
CLASS_SCRIPT = ROOT / "scripts" / "deck_data_class_check.py"
FRONTMATTER_KEYS = {"description", "argument-hint"}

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
