#!/usr/bin/env python3
"""Read-only check of outgoing text before a cloud release.

The evaluator only reports. It does not send the text, release it, open a
connection, read production data, comment, label, approve, merge, or print a GO.

Data classes are ``DataClass`` in ``app.core.schemas``, the same enum
``scripts/deck_data_class_check.py`` uses. This module does not declare another
set of class names.

Sensitive leftovers come from two complementary inputs, not two copies of the
same rules:

* ``app.privacy.scanner.scan_text`` for secrets, email addresses, and the other
  rules that module already owns. Those regexes stay there.
* ``scripts/deck_redaction_patterns.toml`` for the gaps (any IPv4, including
  documentation ranges the scanner ignores, IPv6, Drive links, document ids,
  and names). The file is gitleaks-compatible ``[[rules]]`` with ``id`` and
  ``regex``. There is no ``.gitleaks.toml`` yet; this is the single file a
  later order can merge into it.

``local_only`` stops before any of those checks.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.schemas import DataClass
from app.privacy.normalization import NormalizationError
from app.privacy.scanner import scan_text
from app.redaction.placeholders import PLACEHOLDER_PATTERN

ABORT_LINE = "keine Cloud-Freigabe"
NO_SEND_LINE = "Dieser Check sendet nichts und gibt kein GO."
RELEASABLE_YES = "releasable: yes"
RELEASABLE_NO = "releasable: no"

SENSITIVE = "sensitive"
PLACEHOLDER = "placeholder"
CONTEXT = "context"
_CATEGORIES = (SENSITIVE, PLACEHOLDER, CONTEXT)
_MIN_WORDS = 8
_MIN_MAPPED_VALUE = 4
_PATTERNS_PATH = Path(__file__).resolve().parent / "deck_redaction_patterns.toml"
_TOKEN = re.compile(r"\[\[[^\[\]\n]{1,200}\]\]")
_DOUBT = re.compile(
    r"(?i)(?<![a-z0-9])(?:"
    r"see original|siehe original|as above|siehe oben|wie besprochen|"
    r"as discussed|tbd|todo|lorem ipsum|\?\?\?"
    r")(?![a-z0-9])"
)
_STATE = re.compile(
    r"(?i)(?<![a-z0-9])(?:"
    r"version|stand|status|state|revision|release|entwurf|draft|"
    r"awaiting_approval|queued|blocked|leased|running|review|done|failed|"
    r"cancelled|expired|v\d+(?:\.\d+){1,3}|\d+\.\d+(?:\.\d+)?"
    r")(?![a-z0-9])"
)
_CATEGORY_LABEL = {
    SENSITIVE: "Empfindliche Reste",
    PLACEHOLDER: "Platzhalter",
    CONTEXT: "Kontext",
}
_CLEAN_REASON = {
    SENSITIVE: "Keine Geheimnisse, IP-Adressen, E-Mails, Drive-Links, Doc-IDs oder Namen.",
    PLACEHOLDER: ("Jeder Platzhalter im Text steht in der Liste, und die Zuordnung ist eindeutig."),
    CONTEXT: (
        "Der Text ist ohne das Original verstaendlich und nennt einen Stand oder eine Version."
    ),
}
# Title-case headings in a release note are not person names. Any other
# capitalized word still blocks release. This list is not a detection regex.
_NAME_STOPWORDS = frozenset(
    {
        "across",
        "added",
        "address",
        "all",
        "also",
        "and",
        "another",
        "any",
        "auch",
        "auf",
        "aus",
        "before",
        "bei",
        "between",
        "body",
        "boolean",
        "branch",
        "change",
        "changed",
        "changes",
        "check",
        "class",
        "clean",
        "client",
        "cloud",
        "code",
        "commit",
        "config",
        "contact",
        "control",
        "copyright",
        "current",
        "das",
        "data",
        "deck",
        "default",
        "dem",
        "den",
        "depend",
        "der",
        "des",
        "described",
        "die",
        "dies",
        "diese",
        "dieser",
        "dieses",
        "docs",
        "document",
        "documentation",
        "does",
        "done",
        "dort",
        "draft",
        "during",
        "durch",
        "each",
        "ein",
        "eine",
        "einem",
        "einen",
        "einer",
        "entwurf",
        "error",
        "example",
        "explain",
        "explains",
        "false",
        "field",
        "file",
        "final",
        "first",
        "fixed",
        "for",
        "format",
        "from",
        "fuer",
        "full",
        "header",
        "here",
        "hier",
        "host",
        "info",
        "initial",
        "input",
        "into",
        "ist",
        "its",
        "kind",
        "lane",
        "latest",
        "less",
        "level",
        "license",
        "local",
        "main",
        "many",
        "mit",
        "module",
        "more",
        "most",
        "new",
        "next",
        "nicht",
        "noch",
        "none",
        "not",
        "note",
        "notes",
        "nothing",
        "null",
        "number",
        "nur",
        "oder",
        "ohne",
        "old",
        "only",
        "option",
        "order",
        "other",
        "outgoing",
        "output",
        "over",
        "own",
        "path",
        "port",
        "preview",
        "previous",
        "public",
        "quality",
        "query",
        "readme",
        "ready",
        "redaction",
        "release",
        "remote",
        "removed",
        "report",
        "request",
        "response",
        "result",
        "review",
        "sample",
        "same",
        "schema",
        "schon",
        "second",
        "see",
        "server",
        "service",
        "setting",
        "sind",
        "some",
        "stand",
        "state",
        "status",
        "stays",
        "string",
        "such",
        "task",
        "test",
        "text",
        "than",
        "that",
        "the",
        "then",
        "these",
        "third",
        "this",
        "those",
        "today",
        "trace",
        "true",
        "type",
        "ueber",
        "under",
        "und",
        "updated",
        "version",
        "vom",
        "von",
        "vor",
        "war",
        "warning",
        "werden",
        "what",
        "when",
        "where",
        "which",
        "while",
        "wird",
        "with",
        "without",
        "worker",
        "zum",
        "zur",
    }
)


@dataclass(frozen=True)
class PatternRule:
    """One gitleaks-shaped rule loaded from the pattern file."""

    id: str
    regex: re.Pattern[str]


@dataclass(frozen=True)
class PreviewFinding:
    """A category and the rule id. The matched text is not retained."""

    category: str
    rule: str


@dataclass(frozen=True)
class PreviewReport:
    """Three finding categories, or an immediate local_only abort."""

    data_class: DataClass
    aborted: bool
    findings: tuple[PreviewFinding, ...]

    @property
    def releasable(self) -> bool:
        return not self.aborted and not self.findings

    def markdown(self) -> str:
        """Render the report. Findings name rule ids and not the matched text."""
        if self.aborted:
            lines = [
                ABORT_LINE,
                f"Klasse: {self.data_class.value}",
                NO_SEND_LINE,
                RELEASABLE_NO,
            ]
        else:
            lines = [f"Klasse: {self.data_class.value}", ""]
            lines.append("| Kategorie | Befund | Grund |")
            lines.append("| --- | --- | --- |")
            grouped = _by_category(self.findings)
            for category in _CATEGORIES:
                rules = grouped[category]
                status = "flagged" if rules else "keine"
                reason = _cell(_reason(category, rules))
                lines.append(f"| {_CATEGORY_LABEL[category]} | {status} | {reason} |")
            lines.extend(["", NO_SEND_LINE, RELEASABLE_YES if self.releasable else RELEASABLE_NO])
        text = "\n".join(lines) + "\n"
        if any(line.strip() == "GO" for line in text.splitlines()):
            raise RuntimeError("redaction preview output must not be a GO")
        return text


def load_rules() -> tuple[PatternRule, ...]:
    """Load ``[[rules]]`` from the dedicated pattern file.

    The file is the only regex source this skill adds. Scanner rules are not
    restated in it.
    """
    return _load_rules(str(_PATTERNS_PATH))


def evaluate(payload: Mapping[str, Any]) -> PreviewReport:
    """Check outgoing text. Raises ``ValueError`` when the payload shape is wrong.

    ``local_only`` returns before leftover, placeholder, and context checks.
    Any finding, or any doubt, is not releasable. The report is never a send
    and never a GO.
    """
    data_class = _data_class(payload.get("data_class"))
    if data_class is DataClass.LOCAL_ONLY:
        return PreviewReport(data_class=data_class, aborted=True, findings=())
    text = _text(payload.get("text") if "text" in payload else None)
    entries = () if "placeholders" not in payload else _entries(payload["placeholders"])
    return PreviewReport(
        data_class=data_class,
        aborted=False,
        findings=_findings(text, entries),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Read a JSON payload and print the preview.

    Exit 0 when the text is releasable, 1 when it is not, and 2 when the input
    cannot be read. Nothing is sent.
    """
    parser = argparse.ArgumentParser(
        description="Check outgoing text before a cloud release. Read-only: no send and no GO."
    )
    parser.add_argument(
        "--file",
        type=Path,
        help="Path to the preview JSON. Reads stdin when omitted.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.file is not None:
            raw = args.file.read_text(encoding="utf-8")
        else:
            raw = sys.stdin.read()
        report = evaluate(_load_payload(raw))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    sys.stdout.write(report.markdown())
    if report.releasable:
        return 0
    return 1


@lru_cache(maxsize=1)
def _load_rules(path: str) -> tuple[PatternRule, ...]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError("pattern file cannot be read") from exc
    try:
        data = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError("pattern file is not valid TOML") from exc
    items = data.get("rules")
    if not isinstance(items, list) or not items:
        raise ValueError("pattern file needs rules")
    rules: list[PatternRule] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("pattern rule must be a table")
        rule_id = item.get("id")
        regex = item.get("regex")
        if not isinstance(rule_id, str) or not rule_id:
            raise ValueError("pattern rule needs an id")
        if not isinstance(regex, str) or not regex:
            raise ValueError("pattern rule needs a regex")
        if rule_id in seen:
            raise ValueError("pattern rule id is duplicated")
        seen.add(rule_id)
        try:
            compiled = re.compile(regex)
        except re.error as exc:
            raise ValueError("pattern rule regex is invalid") from exc
        rules.append(PatternRule(rule_id, compiled))
    return tuple(rules)


def _load_payload(raw: str) -> dict[str, Any]:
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


def _data_class(value: object) -> DataClass:
    if not isinstance(value, str):
        raise ValueError("data_class must be a string")
    try:
        return DataClass(value.strip())
    except ValueError:
        raise ValueError("data_class is not a known class") from None


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("text must be a string")
    return value


def _entries(value: object) -> tuple[tuple[str, str], ...]:
    if isinstance(value, dict):
        rows: list[tuple[str, str]] = []
        for key, raw in value.items():
            if not isinstance(key, str) or not isinstance(raw, str):
                raise ValueError("placeholders must map strings to strings")
            rows.append((_token(key), raw))
        return tuple(rows)
    if isinstance(value, list):
        rows = []
        for entry in value:
            if not isinstance(entry, dict):
                raise ValueError("placeholders must be a list of objects")
            rows.extend(_entry_rows(entry))
        return tuple(rows)
    raise ValueError("placeholders must be a list or an object")


def _entry_rows(entry: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    raw_token = entry.get("placeholder")
    if not isinstance(raw_token, str):
        raise ValueError("placeholder must be a string")
    token = _token(raw_token)
    has_value = "value" in entry
    has_description = "description" in entry
    if not has_value and not has_description:
        raise ValueError("placeholder needs a value or a description")
    rows: list[tuple[str, str]] = []
    if has_value:
        if not isinstance(entry["value"], str):
            raise ValueError("placeholder value must be a string")
        rows.append((token, entry["value"]))
    if has_description:
        if not isinstance(entry["description"], str):
            raise ValueError("placeholder description must be a string")
        if not has_value or entry["description"] != entry["value"]:
            rows.append((token, entry["description"]))
    return tuple(rows)


def _token(value: str) -> str:
    token = value.strip()
    if not token or any(char in token for char in "\n\r"):
        raise ValueError("placeholder must be a single non-empty line")
    return token


def _findings(text: str, entries: Sequence[tuple[str, str]]) -> tuple[PreviewFinding, ...]:
    found = [PreviewFinding(SENSITIVE, rule) for rule in _scanner_rules(text)]
    for rule in load_rules():
        if _rule_hits(rule, text):
            found.append(PreviewFinding(SENSITIVE, rule.id))
    if _mapped_value_present(text, entries):
        found.append(PreviewFinding(SENSITIVE, "mapped-value-present"))
    found.extend(PreviewFinding(PLACEHOLDER, rule) for rule in _placeholder_rules(text, entries))
    found.extend(PreviewFinding(CONTEXT, rule) for rule in _context_rules(text))
    order = {category: index for index, category in enumerate(_CATEGORIES)}
    return tuple(sorted(found, key=lambda item: (order[item.category], item.rule)))


def _scanner_rules(text: str) -> tuple[str, ...]:
    try:
        found = scan_text(text, source="preview")
    except NormalizationError:
        return ("scanner:normalization",)
    return tuple(sorted({f"scanner:{item.rule}" for item in found}))


def _rule_hits(rule: PatternRule, text: str) -> bool:
    matches = list(rule.regex.finditer(text))
    if not matches:
        return False
    if rule.id != "leftover-person-name-pair":
        return True
    return any(_pair_is_name(match.group()) for match in matches)


def _pair_is_name(text: str) -> bool:
    words = re.findall(r"[A-Za-z]{2,}", text)
    if len(words) < 2:
        return True
    return any(word.casefold() not in _NAME_STOPWORDS for word in words)


def _placeholder_rules(text: str, entries: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    rules: list[str] = []
    by_token: dict[str, set[str]] = {}
    by_value: dict[str, set[str]] = {}
    for token, raw in entries:
        value = raw.strip().casefold()
        by_token.setdefault(token, set()).add(value)
        if value:
            by_value.setdefault(value, set()).add(token)
    if any(len(values) > 1 for values in by_token.values()):
        rules.append("placeholder-two-values")
    if any(len(tokens) > 1 for tokens in by_value.values()):
        rules.append("placeholder-two-tokens")
    if any(not value.strip() for _, value in entries):
        rules.append("placeholder-empty")
    known = {token for token, _ in entries}
    if any(token not in known for token in _tokens(text)):
        rules.append("placeholder-missing-from-list")
    return tuple(rules)


def _tokens(text: str) -> tuple[str, ...]:
    found = [match.group() for match in _TOKEN.finditer(text)]
    for match in PLACEHOLDER_PATTERN.finditer(text):
        if match.group() not in found:
            found.append(match.group())
    return tuple(found)


def _mapped_value_present(text: str, entries: Sequence[tuple[str, str]]) -> bool:
    plain = _TOKEN.sub(" ", text)
    for token, raw in entries:
        needle = raw.strip()
        if len(needle) < _MIN_MAPPED_VALUE or needle == token or _value_is_generic(needle):
            continue
        if _contains_value(plain, needle):
            return True
    return False


def _value_is_generic(value: str) -> bool:
    words = re.findall(r"[A-Za-z]{2,}", value)
    if not words:
        return False
    return all(word.casefold() in _NAME_STOPWORDS for word in words)


def _contains_value(text: str, value: str) -> bool:
    folded = text.casefold()
    needle = value.casefold()
    if needle.isalnum():
        return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", folded) is not None
    return needle in folded


def _context_rules(text: str) -> tuple[str, ...]:
    plain = _TOKEN.sub(" ", text)
    rules: list[str] = []
    if len(re.findall(r"[A-Za-z]{2,}", plain)) < _MIN_WORDS or _DOUBT.search(plain):
        rules.append("context-not-understandable")
    if _STATE.search(plain) is None:
        rules.append("context-no-state")
    return tuple(rules)


def _by_category(findings: Sequence[PreviewFinding]) -> dict[str, tuple[str, ...]]:
    grouped = {category: [] for category in _CATEGORIES}
    for finding in findings:
        grouped[finding.category].append(finding.rule)
    return {category: tuple(rules) for category, rules in grouped.items()}


def _reason(category: str, rules: Sequence[str]) -> str:
    if not rules:
        return _CLEAN_REASON[category]
    if len(rules) == 1:
        return f"Regel: {rules[0]}"
    return "Regeln: " + ", ".join(rules)


def _cell(value: str) -> str:
    return value.replace("|", "/").replace("\n", " ")


if __name__ == "__main__":
    raise SystemExit(main())
