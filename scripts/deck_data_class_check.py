#!/usr/bin/env python3
"""Read-only data-class check before an order is released.

The evaluator only reports. It does not release an order, send a payload,
comment, label, approve, merge, or print a GO.

There is no lane table in the repository. ``app.redaction.payload._check_lane``
is the gate: ``local_only`` admits only ``Worker.OLLAMA``, and every other
``DataClass`` admits every ``Worker`` when the task policy is neutral.
Allowed lanes are derived by calling that function. Lane names come from the
``Worker`` enum. An unknown name, or a known worker the gate rejects for the
chosen class, is an error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

from app.core.schemas import DataClass, Policy, RequestedBy, TaskKind, TaskV1, Worker
from app.privacy.gate import findings_block
from app.privacy.scanner import Finding, FindingKind, scan_text
from app.redaction.payload import LaneNotAllowedError, _check_lane

NO_RELEASE_LINE = "Freigabe: keine. Dieser Check gibt kein GO und sendet nichts."
DERIVATION_LINE = (
    "Zuordnung: abgeleitet aus app.redaction.payload._check_lane; der Code hat keine Lane-Tabelle."
)

_REASON_LOCAL = (
    "Geheimnisse oder Zugangsdaten bleiben auf dem Host. "
    "Die Datenschranke blockiert sie in jeder Klasse; die strengste Klasse ist local_only."
)
_REASON_NAMES = (
    "Personennamen sind personenbezogene Angaben und gehen nur pseudonymisiert in eine Cloud-Lane."
)
_REASON_LOGS = (
    "Logs koennen Personen oder interne Angaben enthalten und werden "
    "vor einer Cloud-Lane pseudonymisiert."
)
_REASON_PII = "Diese Angabe ist pseudonymisierbar und bleibt damit cloud_redacted."
_REASON_PUBLIC = "Oeffentlicher Code ohne Personen, Logs oder Geheimnisse darf als cloud_ok gelten."
_REASON_UNKNOWN = (
    "Die Datenart ist nicht zugeordnet. Im Zweifel gilt die strengere Klasse local_only."
)
_REASON_SCAN_SECRET = "Der vorhandene Scanner meldet ein Geheimnis. Es bleibt local_only."
_REASON_SCAN_LOCAL = (
    "Der vorhandene Scanner meldet eine Angabe, die cloud_redacted nicht durchlaesst. "
    "Klasse local_only."
)
_REASON_SCAN_REDACT = (
    "Der vorhandene Scanner meldet eine pseudonymisierbare Angabe. Klasse cloud_redacted."
)
_REASON_FILE_SECRET = (
    "Der Pfad nennt Zugangsdaten oder ein Geheimnis. Die Datei wird nicht gelesen. "
    "Klasse local_only."
)
_REASON_FILE_LOG = "Der Pfad nennt Logs. Die Datei wird nicht gelesen. Klasse cloud_redacted."

_RANK = {
    DataClass.CLOUD_OK: 0,
    DataClass.CLOUD_REDACTED: 1,
    DataClass.LOCAL_ONLY: 2,
}


@dataclass(frozen=True)
class _KindRule:
    phrase: str
    data_class: DataClass
    label: str
    reason: str


_KIND_RULES: tuple[_KindRule, ...] = (
    _KindRule("private key", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("api key", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("access token", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("api token", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("auth token", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("bearer token", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("zugangsdaten", DataClass.LOCAL_ONLY, "credentials", _REASON_LOCAL),
    _KindRule("credentials", DataClass.LOCAL_ONLY, "credentials", _REASON_LOCAL),
    _KindRule("credential", DataClass.LOCAL_ONLY, "credentials", _REASON_LOCAL),
    _KindRule("passwort", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("password", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("passwd", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("geheimnisse", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("geheimnis", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("secrets", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("secret", DataClass.LOCAL_ONLY, "secrets", _REASON_LOCAL),
    _KindRule("personennamen", DataClass.CLOUD_REDACTED, "person names", _REASON_NAMES),
    _KindRule("personenname", DataClass.CLOUD_REDACTED, "person names", _REASON_NAMES),
    _KindRule("person names", DataClass.CLOUD_REDACTED, "person names", _REASON_NAMES),
    _KindRule("person name", DataClass.CLOUD_REDACTED, "person names", _REASON_NAMES),
    _KindRule("personen", DataClass.CLOUD_REDACTED, "person names", _REASON_NAMES),
    _KindRule("logdateien", DataClass.CLOUD_REDACTED, "logs", _REASON_LOGS),
    _KindRule("logdatei", DataClass.CLOUD_REDACTED, "logs", _REASON_LOGS),
    _KindRule("log files", DataClass.CLOUD_REDACTED, "logs", _REASON_LOGS),
    _KindRule("log file", DataClass.CLOUD_REDACTED, "logs", _REASON_LOGS),
    _KindRule("logs", DataClass.CLOUD_REDACTED, "logs", _REASON_LOGS),
    _KindRule("log", DataClass.CLOUD_REDACTED, "logs", _REASON_LOGS),
    _KindRule("e mail", DataClass.CLOUD_REDACTED, "email", _REASON_PII),
    _KindRule("email", DataClass.CLOUD_REDACTED, "email", _REASON_PII),
    _KindRule("telefon", DataClass.CLOUD_REDACTED, "phone", _REASON_PII),
    _KindRule("phone", DataClass.CLOUD_REDACTED, "phone", _REASON_PII),
    _KindRule("oeffentlicher quelltext", DataClass.CLOUD_OK, "public code", _REASON_PUBLIC),
    _KindRule("oeffentlicher quellcode", DataClass.CLOUD_OK, "public code", _REASON_PUBLIC),
    _KindRule("oeffentlicher code", DataClass.CLOUD_OK, "public code", _REASON_PUBLIC),
    _KindRule("public documentation", DataClass.CLOUD_OK, "public code", _REASON_PUBLIC),
    _KindRule("public source", DataClass.CLOUD_OK, "public code", _REASON_PUBLIC),
    _KindRule("public code", DataClass.CLOUD_OK, "public code", _REASON_PUBLIC),
)


@dataclass(frozen=True)
class DataRow:
    """One data type, the class it justifies, and why."""

    data_type: str
    data_class: DataClass
    reason: str
    uncertain: bool = False


@dataclass(frozen=True)
class ClassReport:
    """The order class, one reason per data type, and the derived lanes."""

    rows: tuple[DataRow, ...]
    data_class: DataClass
    lanes: tuple[str, ...]
    question: str | None
    error: str | None

    def markdown(self) -> str:
        """Render the report. A lane error stays in the text and is not a release."""
        lines: list[str] = []
        if self.error is not None:
            lines.append(self.error)
            lines.append("")
        lines.append("| Datenart | Klasse | Grund |")
        lines.append("| --- | --- | --- |")
        for row in self.rows:
            lines.append(
                f"| {_cell(row.data_type)} | {row.data_class.value} | {_cell(row.reason)} |"
            )
        lines.append("")
        lines.append(f"Klasse: {self.data_class.value}")
        lines.append("Erlaubte Lanes: " + ", ".join(self.lanes))
        question = self.question if self.question is not None else "keine"
        lines.append(f"Folgefrage: {question}")
        lines.append(NO_RELEASE_LINE)
        lines.append(DERIVATION_LINE)
        text = "\n".join(lines) + "\n"
        if any(line.strip() == "GO" for line in text.splitlines()):
            raise RuntimeError("data class output must not be a GO")
        return text


def allowed_lanes(data_class: DataClass) -> tuple[str, ...]:
    """Workers ``_check_lane`` accepts for this class under a neutral policy.

    The repository has no lane table. This calls the gate once per ``Worker``.
    """
    return _allowed_lanes(data_class)


def evaluate(payload: Mapping[str, Any]) -> ClassReport:
    """Classify an order. Raises ``ValueError`` when the payload shape is wrong.

    A requested lane that is not in the derived mapping sets ``error`` and does
    not change the class. The report is never a release and never a GO.
    """
    order, files, data_types, lanes = _fields(payload)
    rows = _rows(order, files, data_types)
    chosen = _strictest(rows)
    return ClassReport(
        rows=rows,
        data_class=chosen,
        lanes=allowed_lanes(chosen),
        question=_question_for(rows),
        error=_lane_error(lanes, allowed_lanes(chosen)),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Read a JSON order and print the data-class report.

    Exit 0 when the report has no lane error, 1 when a lane is outside the
    mapping, and 2 when the input cannot be read.
    """
    parser = argparse.ArgumentParser(
        description="Justify a data class before release. Read-only: no send and no GO."
    )
    parser.add_argument(
        "--file",
        type=Path,
        help="Path to the order JSON. Reads stdin when omitted.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.file is not None:
            raw = args.file.read_text(encoding="utf-8")
        else:
            raw = sys.stdin.read()
        payload = load_payload(raw)
        report = evaluate(payload)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    sys.stdout.write(report.markdown())
    if report.error is not None:
        return 1
    return 0


def load_payload(raw: str) -> dict[str, Any]:
    """Parse a JSON object. Raises ``ValueError`` when the text is not one."""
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


@lru_cache(maxsize=8)
def _allowed_lanes(data_class: DataClass) -> tuple[str, ...]:
    task = _probe_task(data_class)
    allowed: list[str] = []
    for worker in Worker:
        try:
            _check_lane(task, worker)
        except LaneNotAllowedError:
            continue
        allowed.append(worker.value)
    return tuple(allowed)


def _probe_task(data_class: DataClass) -> TaskV1:
    """Neutral task. Only ``data_class`` varies; policy does not forbid a worker."""
    return TaskV1(
        schema_version="task.v1",
        task_id=UUID("00000000-0000-4000-8000-000000000001"),
        parent_task_id=None,
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
        requested_by=RequestedBy.SYSTEM,
        kind=TaskKind.CLASSIFY,
        title="data class probe",
        instructions="probe",
        inputs=[],
        context_refs=[],
        data_class=data_class,
        policy=Policy(),
        acceptance=[],
        fallback_chain=[Worker.OLLAMA],
        labels={},
    )


def _fields(
    payload: Mapping[str, Any],
) -> tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    order = _text(payload.get("order", ""), "order")
    files = _strings(payload.get("files", []), "files")
    data_types = _strings(payload.get("data_types", []), "data_types")
    lanes = _strings(payload.get("lanes", []), "lanes")
    return order, files, data_types, lanes


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value.strip()


def _strings(value: object, name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list of strings")
    items: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise ValueError(f"{name} must be a list of strings")
        items.append(entry.strip())
    return tuple(items)


def _rows(order: str, files: Sequence[str], data_types: Sequence[str]) -> tuple[DataRow, ...]:
    rows: list[DataRow] = []
    seen_labels: set[str] = set()
    for raw in data_types:
        if not raw:
            continue
        matched = _match_rules(raw)
        classes = {rule.data_class for rule in matched}
        if len(classes) == 1:
            rule = matched[0]
            rows.append(DataRow(_safe_label(raw), rule.data_class, rule.reason))
            seen_labels.add(rule.label)
            continue
        if len(classes) > 1:
            for rule in matched:
                if rule.label in seen_labels and rule.data_class in classes:
                    continue
                rows.append(DataRow(rule.label, rule.data_class, rule.reason, uncertain=True))
                seen_labels.add(rule.label)
            continue
        rows.append(
            DataRow(_safe_label(raw), DataClass.LOCAL_ONLY, _REASON_UNKNOWN, uncertain=True)
        )
    for path in files:
        if not path:
            continue
        kind = _file_kind(path)
        if kind is None:
            continue
        if kind == "local":
            rows.append(DataRow(_safe_label(path), DataClass.LOCAL_ONLY, _REASON_FILE_SECRET))
        else:
            rows.append(DataRow(_safe_label(path), DataClass.CLOUD_REDACTED, _REASON_FILE_LOG))
    for rule in _match_rules(order):
        if rule.label in seen_labels:
            continue
        rows.append(DataRow(rule.label, rule.data_class, rule.reason))
        seen_labels.add(rule.label)
    present = {row.data_class for row in rows if not row.uncertain}
    for finding in _findings(order, data_types):
        data_class = _finding_class(finding)
        if data_class in present:
            continue
        rows.append(
            DataRow(
                f"scanner {finding.rule}",
                data_class,
                _finding_reason(finding, data_class),
            )
        )
        present.add(data_class)
    if not rows:
        rows.append(DataRow("Auftrag", DataClass.LOCAL_ONLY, _REASON_UNKNOWN, uncertain=True))
    return tuple(rows)


def _findings(order: str, data_types: Sequence[str]) -> tuple[Finding, ...]:
    chunks = [order, *data_types]
    text = "\n".join(chunk for chunk in chunks if chunk)
    if not text:
        return ()
    found = scan_text(text, source="order")
    unique: list[Finding] = []
    seen: set[str] = set()
    for finding in sorted(found, key=lambda item: (item.rule, item.start)):
        if finding.rule in seen:
            continue
        seen.add(finding.rule)
        unique.append(finding)
    return tuple(unique)


def _finding_class(finding: Finding) -> DataClass:
    single = (finding,)
    if findings_block(DataClass.LOCAL_ONLY, single):
        return DataClass.LOCAL_ONLY
    if findings_block(DataClass.CLOUD_REDACTED, single):
        return DataClass.LOCAL_ONLY
    return DataClass.CLOUD_REDACTED


def _finding_reason(finding: Finding, data_class: DataClass) -> str:
    if finding.kind == FindingKind.SECRET:
        return _REASON_SCAN_SECRET
    if data_class == DataClass.LOCAL_ONLY:
        return _REASON_SCAN_LOCAL
    return _REASON_SCAN_REDACT


def _file_kind(path: str) -> str | None:
    """Classify a path string. The file itself is never opened."""
    normalized = path.replace("\\", "/")
    base = normalized.rsplit("/", 1)[-1].casefold()
    segments = [part.casefold() for part in normalized.split("/") if part]
    if (
        base in {".env", "id_rsa", "id_ed25519"}
        or base.startswith(".env.")
        or base.endswith(".env")
        or base.startswith("id_rsa")
        or base.endswith((".pem", ".key"))
        or "credential" in base
        or "secret" in base
        or "password" in base
        or "passwd" in base
    ):
        return "local"
    if base.endswith(".log") or "logs" in segments or "log" in segments:
        return "log"
    return None


def _match_rules(text: str) -> tuple[_KindRule, ...]:
    normalized = _normalize(text)
    if not normalized:
        return ()
    found: list[_KindRule] = []
    labels: set[str] = set()
    for rule in sorted(_KIND_RULES, key=lambda item: len(item.phrase), reverse=True):
        if rule.label in labels:
            continue
        if _has_phrase(normalized, rule.phrase):
            found.append(rule)
            labels.add(rule.label)
    return tuple(found)


def _normalize(text: str) -> str:
    folded = text.casefold()
    folded = folded.replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def _has_phrase(normalized: str, phrase: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", normalized) is not None


def _safe_label(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if any(item.kind == FindingKind.SECRET for item in scan_text(cleaned, source="label")):
        return "secrets"
    if len(cleaned) > 120:
        return cleaned[:117] + "..."
    return cleaned


def _strictest(rows: Sequence[DataRow]) -> DataClass:
    return max((row.data_class for row in rows), key=lambda item: _RANK[item])


def _question_for(rows: Sequence[DataRow]) -> str | None:
    classes = {row.data_class for row in rows}
    uncertain = any(row.uncertain for row in rows)
    if len(classes) <= 1 and not uncertain:
        return None
    ordered = sorted(classes, key=lambda item: _RANK[item])
    strict = max(classes, key=lambda item: _RANK[item]).value
    if len(classes) > 1:
        return (
            f"Die genannten Datenarten begruenden {_join_classes(ordered)}. "
            f"Es gilt die strengere Klasse {strict}. "
            "Welche Datenart soll fuer die Freigabe gelten?"
        )
    return (
        "Die Datenart ist nicht eindeutig zugeordnet. "
        f"Es gilt die strengere Klasse {strict}. "
        "Enthaelt sie Personen, Logs oder Geheimnisse?"
    )


def _join_classes(classes: Sequence[DataClass]) -> str:
    values = [item.value for item in classes]
    if len(values) == 1:
        return values[0]
    if len(values) == 2:
        return f"{values[0]} und {values[1]}"
    return ", ".join(values[:-1]) + " und " + values[-1]


def _lane_error(lanes: Sequence[str], allowed: Sequence[str]) -> str | None:
    known = {worker.value for worker in Worker}
    allowed_set = set(allowed)
    for lane in lanes:
        if lane not in known or lane not in allowed_set:
            return f'Fehler: Lane "{lane}" ist nicht in der Zuordnung.'
    return None


def _cell(value: str) -> str:
    return value.replace("|", "/").replace("\n", " ")


if __name__ == "__main__":
    raise SystemExit(main())
