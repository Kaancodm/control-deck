#!/usr/bin/env python3
"""Read-only evidence check before someone asks for a GO on a pull request.

The evaluator never comments, labels, approves, merges, or prints a GO.
It does not call the GitHub CLI and it does not open a connection.

GO freshness does not use a commit's author or committer date. Those values
are git metadata and can be rewritten, including by a rebase that keeps an
older date. The clock is the server-side time at which the current head SHA
became the PR head:

- GraphQL ``timelineItems`` of type ``HeadRefForcePushedEvent``, field
  ``createdAt`` (schema: the date and time when that event object was
  created), when ``afterCommit.oid`` is the head SHA.
- The REST timeline event ``head_ref_force_pushed``, field ``created_at``,
  when ``commit_id`` is the head SHA.

``PullRequestCommit`` has no timestamp of its own, and the REST ``committed``
event has no ``created_at``. Their ``committedDate`` / committer date is
ignored. ``Commit.pushedDate`` is not part of the current schema.
``gh pr view --json comments`` does not return ``updatedAt``.

When no matching force-push event is present, a GO counts only if it was
created strictly after the latest unedited review comment that starts with
``Code-Pruefer OK`` or ``Gemini-Gegencheck OK`` and names the full head SHA.
A comment whose ``updatedAt`` is later than ``createdAt`` was edited on
GitHub and does not count.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

READY_LINE = "bereit fuer GO-Anfrage"
NOT_READY_PREFIX = "nicht bereit: "
GO_AUTHOR = "Kaancodm"
GEMINI_PREFIX = "Gemini-Gegencheck OK"
CODE_PRUEFER_PREFIX = "Code-Pruefer OK"
REVIEW_PREFIXES = (CODE_PRUEFER_PREFIX, GEMINI_PREFIX)
MIN_SHA_PREFIX = 7
EDITED_REASON = "Kommentar bearbeitet"

Status = Literal["da", "fehlt", "veraltet"]

_HEX = re.compile(r"^[0-9a-f]+$")
_HEX_TOKEN = re.compile(r"(?<![0-9a-f])[0-9a-f]{7,64}(?![0-9a-f])")
_COMMENT_URL_ID = re.compile(r"issuecomment-(\d{4,})")
_FAILURE = frozenset(
    {
        "FAILURE",
        "CANCELLED",
        "CANCELED",
        "TIMED_OUT",
        "ACTION_REQUIRED",
        "STARTUP_FAILURE",
        "ERROR",
        "STALE",
        "NEUTRAL",
        "SKIPPED",
    }
)
_PENDING = frozenset(
    {
        "QUEUED",
        "IN_PROGRESS",
        "PENDING",
        "WAITING",
        "REQUESTED",
        "EXPECTED",
    }
)


@dataclass(frozen=True)
class EvidenceRow:
    """One evidence line: name, da/fehlt/veraltet, and where it was read."""

    beleg: str
    status: Status
    quelle: str


@dataclass(frozen=True)
class EvidenceReport:
    """Table rows plus the single conclusion line."""

    rows: tuple[EvidenceRow, ...]
    conclusion: str

    def markdown(self) -> str:
        """Render the table and exactly one conclusion line."""
        lines = [
            "| Beleg | Status (da / fehlt / veraltet) | Quelle |",
            "| --- | --- | --- |",
        ]
        for row in self.rows:
            beleg = _cell(row.beleg)
            quelle = _cell(row.quelle)
            lines.append(f"| {beleg} | {row.status} | {quelle} |")
        lines.append(self.conclusion)
        text = "\n".join(lines) + "\n"
        if any(line.strip() == "GO" for line in text.splitlines()):
            raise RuntimeError("evidence output must not be a GO")
        return text


def evaluate(payload: Mapping[str, Any]) -> EvidenceReport:
    """Return evidence rows and one conclusion for a pull-request snapshot.

    ``payload`` accepts a flat object or the GraphQL envelope
    ``data.repository.pullRequest``. Commit dates are not a GO clock.
    The head-arrival time comes from ``HeadRefForcePushedEvent.createdAt``
    or the REST event ``head_ref_force_pushed``. Without that event, the GO
    must be newer than the latest unedited review comment that names the
    full head SHA. Labels are ignored. A GO is never produced.
    """
    flat = _as_payload(payload)
    head = _string_field(flat, ("head_sha", "headRefOid", "headSha"))
    reviewed = _string_field(flat, ("reviewed_sha", "reviewedSha"))
    checks = _check_list(flat)
    comments = _comment_list(flat)
    pr_body = _string_field(flat, ("pr_body", "body", "prBody"), lower=False)
    arrival = _head_arrival(flat, head)

    rows = (
        _head_row(head, reviewed),
        _ci_row(checks, head),
        _code_pruefer_row(head, reviewed),
        *_gemini_rows(comments, reviewed, pr_body),
        _go_row(comments, arrival, head),
    )
    return EvidenceReport(rows=rows, conclusion=_conclude(rows))


def main(argv: Sequence[str] | None = None) -> int:
    """Read a JSON snapshot and print the evidence table.

    Exit 0 when the conclusion is ready, 1 when it is not, 2 on bad input.
    """
    parser = argparse.ArgumentParser(
        description="Check pull-request evidence. Read-only: no comments, labels, or GO."
    )
    parser.add_argument("--reviewed-sha", required=True)
    parser.add_argument(
        "--file",
        type=Path,
        help="Path to the GraphQL JSON. Reads stdin when omitted.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.file is not None:
            raw = args.file.read_text(encoding="utf-8")
        else:
            raw = sys.stdin.read()
        payload = load_payload(raw)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    payload["reviewed_sha"] = args.reviewed_sha
    report = evaluate(payload)
    sys.stdout.write(report.markdown())
    if report.conclusion == READY_LINE:
        return 0
    return 1


def load_payload(raw: str) -> dict[str, Any]:
    """Parse a JSON object. Raises ValueError when the text is not one."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("JSON root must be an object")
    typed: dict[str, Any] = {}
    for key, value in data.items():
        if not isinstance(key, str):
            raise ValueError("JSON keys must be strings")
        typed[key] = value
    return typed


def _conclude(rows: Sequence[EvidenceRow]) -> str:
    reasons: list[str] = []
    for row in rows:
        if row.status == "da":
            continue
        if row.status == "veraltet":
            reasons.append(f"{row.beleg} veraltet")
        else:
            reasons.append(f"{row.beleg} fehlt")
    if not reasons:
        return READY_LINE
    return NOT_READY_PREFIX + ", ".join(reasons)


def _head_row(head: str, reviewed: str) -> EvidenceRow:
    if not head or not reviewed:
        return EvidenceRow("Head-Commit", "fehlt", "Head-SHA oder gepruefter SHA leer")
    if _same_commit(head, reviewed):
        return EvidenceRow("Head-Commit", "da", f"head {head}")
    return EvidenceRow("Head-Commit", "veraltet", f"head {head}, geprueft {reviewed}")


def _code_pruefer_row(head: str, reviewed: str) -> EvidenceRow:
    if not reviewed:
        return EvidenceRow("Code-Pruefer", "fehlt", "OK nennt keinen SHA")
    if head and _same_commit(head, reviewed):
        return EvidenceRow("Code-Pruefer", "da", f"OK nennt {reviewed}")
    if head:
        return EvidenceRow("Code-Pruefer", "veraltet", f"OK nennt {reviewed}")
    return EvidenceRow("Code-Pruefer", "fehlt", f"OK nennt {reviewed}, Head fehlt")


def _ci_row(checks: Sequence[Mapping[str, Any]], head: str) -> EvidenceRow:
    quality = [item for item in checks if _check_name(item) == "quality"]
    gate = [item for item in checks if _check_name(item) == "rule-gate"]
    quality_status, quality_detail = _view_checks("quality", quality, head)
    if not gate:
        return EvidenceRow("CI", quality_status, quality_detail)
    gate_status, gate_detail = _view_checks("rule-gate", gate, head)
    status: Status = "da"
    if quality_status == "veraltet" or gate_status == "veraltet":
        status = "veraltet"
    elif quality_status != "da" or gate_status != "da":
        status = "fehlt"
    return EvidenceRow("CI", status, f"{quality_detail}; {gate_detail}")


def _view_checks(name: str, items: Sequence[Mapping[str, Any]], head: str) -> tuple[Status, str]:
    if not items:
        return "fehlt", f"{name} nicht vorhanden"
    status: Status = "da"
    details: list[str] = []
    for item in items:
        if not _on_head(item, head):
            status = "veraltet"
            details.append(f"{name} nicht auf Head")
            continue
        kind = _check_kind(item)
        if kind == "SUCCESS":
            details.append(f"{name} SUCCESS")
            continue
        if status != "veraltet":
            status = "fehlt"
        label = "PENDING" if kind == "PENDING" else "FAILURE"
        details.append(f"{name} {label}")
    return status, "; ".join(details)


def _gemini_rows(
    comments: Sequence[Mapping[str, Any]], reviewed: str, pr_body: str
) -> tuple[EvidenceRow, EvidenceRow]:
    qualifying: list[Mapping[str, Any]] = []
    edited = False
    for comment in comments:
        body = _comment_body(comment)
        if not _starts_gemini(body) or not _names_sha(body, reviewed):
            continue
        if _edited(comment):
            edited = True
            continue
        qualifying.append(comment)
    if not qualifying:
        if edited:
            return (
                EvidenceRow("Gemini-Gegencheck", "fehlt", EDITED_REASON),
                EvidenceRow("Gemini-Kommentar-ID", "fehlt", EDITED_REASON),
            )
        missing = "kein Kommentar beginnt mit Gemini-Gegencheck OK und nennt den SHA"
        return (
            EvidenceRow("Gemini-Gegencheck", "fehlt", missing),
            EvidenceRow("Gemini-Kommentar-ID", "fehlt", "kein Gemini-Kommentar"),
        )
    ordered = sorted(qualifying, key=_comment_sort_key)
    named: list[tuple[Mapping[str, Any], str]] = []
    for comment in ordered:
        ident = _named_identifier(comment, pr_body)
        if ident is not None:
            named.append((comment, ident))
    latest = ordered[-1]
    comment_row = EvidenceRow("Gemini-Gegencheck", "da", f"Kommentar {_preferred_id(latest)}")
    if not named:
        missing_id = f"Kommentar {_preferred_id(latest)} nicht im PR-Text"
        return comment_row, EvidenceRow("Gemini-Kommentar-ID", "fehlt", missing_id)
    return comment_row, EvidenceRow("Gemini-Kommentar-ID", "da", f"PR-Text nennt {named[-1][1]}")


def _go_row(
    comments: Sequence[Mapping[str, Any]], arrival: datetime | None, head: str
) -> EvidenceRow:
    candidates: list[Mapping[str, Any]] = []
    edited = False
    for comment in comments:
        if _comment_body(comment).strip() != "GO" or _author(comment) != GO_AUTHOR:
            continue
        if _edited(comment):
            edited = True
            continue
        candidates.append(comment)
    if not candidates:
        if edited:
            return EvidenceRow("GO", "fehlt", EDITED_REASON)
        return EvidenceRow("GO", "fehlt", "kein Kommentar von Kaancodm mit Text GO")
    deadline: datetime | None
    if arrival is not None:
        deadline = arrival
        stale_reason = "GO von Kaancodm liegt nicht nach der Ankunft des Head auf dem PR"
    else:
        deadline = _review_anchor_time(comments, head)
        stale_reason = "GO von Kaancodm liegt nicht nach dem Review-Kommentar zum Head"
    if deadline is None:
        return EvidenceRow(
            "GO",
            "fehlt",
            "kein serverseitiger Ankunftszeitpunkt und kein Review-Kommentar zum Head",
        )
    fresh: list[tuple[datetime, Mapping[str, Any]]] = []
    stale = False
    untimed = False
    for comment in candidates:
        stamp = _created(comment)
        if stamp is None:
            untimed = True
            continue
        if stamp > deadline:
            fresh.append((stamp, comment))
        else:
            stale = True
    if fresh:
        fresh.sort(key=lambda item: item[0])
        ident = _preferred_id(fresh[-1][1])
        return EvidenceRow("GO", "da", f"Kommentar {ident}, {GO_AUTHOR}")
    if stale:
        return EvidenceRow("GO", "veraltet", stale_reason)
    if untimed:
        return EvidenceRow("GO", "fehlt", "Zeitstempel des GO fehlt")
    return EvidenceRow("GO", "fehlt", "kein Kommentar von Kaancodm mit Text GO")


def _same_commit(left: str, right: str) -> bool:
    pair = (_normalize_sha(left), _normalize_sha(right))
    if not pair[0] or not pair[1]:
        return False
    if _HEX.fullmatch(pair[0]) is None or _HEX.fullmatch(pair[1]) is None:
        return False
    if pair[0] == pair[1]:
        return True
    short, long = pair if len(pair[0]) <= len(pair[1]) else (pair[1], pair[0])
    return len(short) >= MIN_SHA_PREFIX and long.startswith(short)


def _names_sha(text: str, sha: str) -> bool:
    needle = _normalize_sha(sha)
    if len(needle) < MIN_SHA_PREFIX or _HEX.fullmatch(needle) is None:
        return False
    lowered = text.lower()
    if needle in lowered:
        return True
    for match in _HEX_TOKEN.finditer(lowered):
        token = match.group(0)
        if token.startswith(needle) or needle.startswith(token):
            return True
    return False


def _starts_gemini(body: str) -> bool:
    return _starts_prefix(body, GEMINI_PREFIX)


def _starts_prefix(body: str, prefix: str) -> bool:
    text = body.lstrip()
    if not text.startswith(prefix):
        return False
    rest = text[len(prefix) :]
    return rest == "" or rest[0].isspace()


def _names_exact_sha(text: str, sha: str) -> bool:
    needle = _normalize_sha(sha)
    if len(needle) < MIN_SHA_PREFIX or _HEX.fullmatch(needle) is None:
        return False
    return any(match.group(0) == needle for match in _HEX_TOKEN.finditer(text.lower()))


def _check_name(check: Mapping[str, Any]) -> str:
    for key in ("name", "context"):
        raw = check.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _check_kind(check: Mapping[str, Any]) -> str:
    conclusion = _upper(check.get("conclusion")) or _upper(check.get("state"))
    if conclusion == "SUCCESS":
        return "SUCCESS"
    if conclusion in _FAILURE:
        return "FAILURE"
    status = _upper(check.get("status"))
    if conclusion == "" or status in _PENDING:
        return "PENDING"
    return "FAILURE"


def _on_head(check: Mapping[str, Any], head: str) -> bool:
    for key in ("sha", "headSha", "head_sha"):
        raw = check.get(key)
        if isinstance(raw, str) and raw.strip():
            return _same_commit(raw, head)
    return True


def _as_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    if isinstance(data, dict):
        repository = data.get("repository")
        if isinstance(repository, dict):
            pull_request = repository.get("pullRequest")
            if isinstance(pull_request, dict):
                flat = _string_keyed(pull_request)
                for key in ("reviewed_sha", "reviewedSha"):
                    if key not in flat and key in payload:
                        flat[key] = payload[key]
                return flat
    return _string_keyed(payload)


def _string_keyed(value: Mapping[str, Any]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, item in value.items():
        if isinstance(key, str):
            flat[key] = item
    return flat


def _check_list(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("checks")
    if raw is None:
        raw = payload.get("statusCheckRollup")
    if isinstance(raw, dict):
        contexts = raw.get("contexts")
        if isinstance(contexts, dict):
            raw = contexts.get("nodes")
        elif isinstance(contexts, list):
            raw = contexts
        else:
            raw = raw.get("nodes")
    return _mappings(raw)


def _comment_list(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("comments")
    if isinstance(raw, dict):
        raw = raw.get("nodes")
    return _mappings(raw)


def _timeline_nodes(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for key in ("timelineItems", "timeline"):
        raw = payload.get(key)
        if isinstance(raw, dict):
            raw = raw.get("nodes")
        nodes.extend(_mappings(raw))
    return nodes


def _head_arrival(payload: Mapping[str, Any], head: str) -> datetime | None:
    """Latest server-side time at which this head SHA was force-pushed onto the PR."""
    found: list[datetime] = []
    for node in _timeline_nodes(payload):
        stamp = _force_push_arrival(node, head)
        if stamp is not None:
            found.append(stamp)
    if not found:
        return None
    return max(found)


def _force_push_arrival(node: Mapping[str, Any], head: str) -> datetime | None:
    typename = node.get("__typename")
    event = node.get("event")
    is_force = typename == "HeadRefForcePushedEvent" or event == "head_ref_force_pushed"
    if not is_force:
        return None
    sha = _event_sha(node)
    if not sha or not _same_commit(sha, head):
        return None
    return _parse_time(node.get("createdAt") or node.get("created_at"))


def _event_sha(node: Mapping[str, Any]) -> str:
    after = node.get("afterCommit")
    if isinstance(after, dict):
        oid = _commit_oid(after)
        if oid:
            return oid
    for key in ("commit_id", "commitId", "oid", "sha"):
        raw = node.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _review_anchor_time(comments: Sequence[Mapping[str, Any]], head: str) -> datetime | None:
    latest: datetime | None = None
    for comment in comments:
        if _edited(comment):
            continue
        body = _comment_body(comment)
        if not any(_starts_prefix(body, prefix) for prefix in REVIEW_PREFIXES):
            continue
        if not _names_exact_sha(body, head):
            continue
        stamp = _created(comment)
        if stamp is None:
            continue
        if latest is None or stamp > latest:
            latest = stamp
    return latest


def _commit_oid(commit: Mapping[str, Any]) -> str:
    for key in ("oid", "sha"):
        raw = commit.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return ""


def _author(comment: Mapping[str, Any]) -> str:
    author = comment.get("author")
    if isinstance(author, str):
        return author.strip()
    if isinstance(author, dict):
        login = author.get("login")
        if isinstance(login, str):
            return login.strip()
    user = comment.get("user")
    if isinstance(user, dict):
        login = user.get("login")
        if isinstance(login, str):
            return login.strip()
    return ""


def _comment_body(comment: Mapping[str, Any]) -> str:
    body = comment.get("body")
    if isinstance(body, str):
        return body
    return ""


def _created(comment: Mapping[str, Any]) -> datetime | None:
    return _parse_time(comment.get("created_at") or comment.get("createdAt"))


def _updated(comment: Mapping[str, Any]) -> datetime | None:
    return _parse_time(comment.get("updated_at") or comment.get("updatedAt"))


def _edited(comment: Mapping[str, Any]) -> bool:
    created = _created(comment)
    updated = _updated(comment)
    if created is None or updated is None:
        return False
    return updated > created


def _comment_sort_key(comment: Mapping[str, Any]) -> tuple[int, datetime]:
    stamp = _created(comment)
    if stamp is None:
        return (0, datetime.min.replace(tzinfo=UTC))
    return (1, stamp)


def _identifiers(comment: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("databaseId", "database_id", "id", "node_id"):
        text = _identifier_text(comment.get(key))
        if text is not None and text not in found:
            found.append(text)
    url = comment.get("url")
    if isinstance(url, str):
        match = _COMMENT_URL_ID.search(url)
        if match is not None and match.group(1) not in found:
            found.append(match.group(1))
    return found


def _identifier_text(value: object) -> str | None:
    if isinstance(value, int) and value >= 0:
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if len(text) < 4:
        return None
    return text


def _preferred_id(comment: Mapping[str, Any]) -> str:
    idents = _identifiers(comment)
    for ident in idents:
        if ident.isdigit():
            return ident
    if idents:
        return idents[0]
    return "ohne-id"


def _named_identifier(comment: Mapping[str, Any], pr_body: str) -> str | None:
    for ident in _identifiers(comment):
        if _body_names(pr_body, ident):
            return ident
    return None


def _body_names(pr_body: str, ident: str) -> bool:
    if ident.isdigit():
        return re.search(rf"(?<!\d){re.escape(ident)}(?!\d)", pr_body) is not None
    return ident in pr_body


def _string_field(payload: Mapping[str, Any], keys: tuple[str, ...], *, lower: bool = True) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str):
            text = value.strip()
            return text.lower() if lower else text
    return ""


def _mappings(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items: list[dict[str, Any]] = []
    for entry in value:
        if isinstance(entry, dict):
            copied: dict[str, Any] = {}
            for key, item in entry.items():
                if isinstance(key, str):
                    copied[key] = item
            items.append(copied)
    return items


def _normalize_sha(value: str) -> str:
    return value.strip().lower()


def _upper(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().upper()


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _cell(value: str) -> str:
    return value.replace("|", "/").replace("\n", " ")


if __name__ == "__main__":
    raise SystemExit(main())
