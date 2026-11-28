"""Frontmatter of Claude commands and the read-only PR evidence check."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from scripts.deck_pr_evidence import READY_LINE, EvidenceReport, evaluate

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = ROOT / ".claude" / "commands"
SCRIPT = ROOT / "scripts" / "deck_pr_evidence.py"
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
