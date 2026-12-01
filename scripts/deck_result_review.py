#!/usr/bin/env python3
"""Read-only check of a worker result against its order.

The evaluator only reports fulfilment. It does not judge code quality, merge,
comment, label, approve, send, read production data, or print a GO.

Orders follow ``/plan-ticket``: the goal is ``## Ziel``, and each acceptance
criterion is one data row in the ``Befehl | Erwartet`` table under the
``## Abnahme`` heading (``tasks/TEMPLATE.md``). A claim in the worker report
is not evidence. Evidence is a log block that repeats the command and the
expected text, or a ``path:line`` citation in that report that the diff covers.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FULFILLED = "erfuellt"
PARTIAL = "teilweise"
MISSED = "nicht erfuellt"
BACK_TO_PLANNER = "zurueck an Planer"
GAP_NONE = "keine"
GAP_CLAIM = "Behauptung ohne Beleg"
GAP_MISSING = "kein Beleg"
GAP_RED = "Testlog rot"
GAP_NOT_IN_DIFF = "Beleg nicht im Diff"
EVIDENCE_MISSING = "fehlt"
NO_ACTION_LINE = "Dieser Check merget nicht, gibt kein GO und sendet nichts."
RED_LOG_LINE = "Testlog: rot"

_H2 = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_SEPARATOR = re.compile(r"^:?-{3,}:?$")
_CITE = re.compile(
    r"(?<![\w./-])(?!Log\b)"
    r"((?:\.?[\w.-]+)(?:/(?:\.?[\w.-]+))*)"
    r":(\d+)(?:-(\d+))?(?![\w])"
)
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_CLAIM = re.compile(
    r"(?i)(?<![a-z0-9])(?:"
    r"erfuellt|erf\u00fcllt|bestanden|passed|gruen|gr\u00fcn|erfolgreich|exit\s*0"
    r")(?![a-z0-9])"
)
_CODE_SPAN = re.compile(r"`+([^`]*)`+")
_RED = re.compile(
    r"(?im)^(?:=+\s*(?:FAILURES|ERRORS)\s*=+|FAILED\b"
    r"|exit(?:\s+code)?\s*:?\s*[1-9]\d*\s*$|make:\s*\*\*\*)"
    r"|(?:^|[^\d.])[1-9]\d*\s+failed\b(?!\s+(?!in\b)[A-Za-z])"
    r"|(?:^|[^\d.])[1-9]\d*\s+error(?:s|\(s\))?(?![\w])"
    r"(?!\s+(?!in\b)[A-Za-z])"
)


@dataclass(frozen=True)
class Criterion:
    """One acceptance row: the check command and the expected result."""

    command: str
    expected: str


@dataclass(frozen=True)
class ReviewRow:
    """One criterion, the evidence that backs it, and the gap when it does not."""

    command: str
    expected: str
    evidence: str
    gap: str

    @property
    def criterion(self) -> str:
        return f"`{self.command}` -> {self.expected}"


@dataclass(frozen=True)
class ReviewReport:
    """The goal, one row per criterion, and the fulfilment verdict."""

    goal: str
    rows: tuple[ReviewRow, ...]
    verdict: str
    log_red: bool

    def markdown(self) -> str:
        """Render the table, then the verdict. The text is never a GO."""
        lines: list[str] = []
        if self.goal:
            lines.append(f"Ziel: {_cell(self.goal)}")
            lines.append("")
        lines.append("| Kriterium | Beleg (Datei/Zeile/Log) | Luecke |")
        lines.append("| --- | --- | --- |")
        for row in self.rows:
            lines.append(f"| {_cell(row.criterion)} | {_cell(row.evidence)} | {_cell(row.gap)} |")
        lines.append("")
        if self.log_red:
            lines.append(RED_LOG_LINE)
        lines.append(self.verdict)
        lines.append(NO_ACTION_LINE)
        text = "\n".join(lines) + "\n"
        if any(line.strip() == "GO" for line in text.splitlines()):
            raise RuntimeError("result review output must not be a GO")
        return text


@dataclass(frozen=True)
class _Block:
    lines: tuple[tuple[int, str], ...]


def evaluate(payload: Mapping[str, Any]) -> ReviewReport:
    """Compare a result with its order. Raises ``ValueError`` on a bad payload.

    An order without a ``Befehl | Erwartet`` data row raises
    ``ValueError`` with the text ``zurueck an Planer``. The report is never a
    merge and never a GO.
    """
    order = _text_field(payload, "order", required=True)
    diff = _text_field(payload, "diff", required=False)
    report = _text_field(payload, "report", required=False)
    test_log = _text_field(payload, "test_log", required=False)
    goal, criteria = _parse_order(order)
    rows = tuple(
        _row(criterion, report, test_log, criteria, _diff_lines(diff)) for criterion in criteria
    )
    log_red = any(_RED.search(line) for line in test_log.splitlines())
    return ReviewReport(goal=goal, rows=rows, verdict=_verdict(rows, log_red), log_red=log_red)


def main(argv: Sequence[str] | None = None) -> int:
    """Read a JSON result and print the fulfilment report.

    Exit 0 when the result is fulfilled, 1 when it is partial or missed, and
    2 when the input cannot be read or the order has no acceptance table.
    Nothing is merged and nothing is sent.
    """
    parser = argparse.ArgumentParser(
        description="Check a worker result against its order. Read-only: no merge and no GO."
    )
    parser.add_argument(
        "--file",
        type=Path,
        help="Path to the result JSON. Reads stdin when omitted.",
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
    if report.verdict == FULFILLED:
        return 0
    return 1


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


def _text_field(payload: Mapping[str, Any], key: str, *, required: bool) -> str:
    if key not in payload:
        if required:
            raise ValueError(f"{key} must be a string")
        return ""
    value = payload[key]
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def _parse_order(order: str) -> tuple[str, tuple[Criterion, ...]]:
    goal = ""
    criteria: tuple[Criterion, ...] = ()
    for title, body in _sections(order):
        folded = title.casefold()
        if folded.startswith("ziel") and not goal:
            goal = _goal(body)
        elif folded.startswith("abnahme") and not criteria:
            criteria = _criteria(body)
    if not criteria:
        raise ValueError(BACK_TO_PLANNER)
    return goal, criteria


def _sections(text: str) -> list[tuple[str, str]]:
    matches = list(_H2.finditer(text))
    sections: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append((match.group(1).strip(), text[start:end]))
    return sections


def _goal(body: str) -> str:
    plain = _COMMENT.sub("", body).strip()
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", plain) if part.strip()]
    if not paragraphs:
        return ""
    collapsed = re.sub(r"\s+", " ", paragraphs[0]).strip()
    if len(collapsed) > 180:
        return collapsed[:177] + "..."
    return collapsed


def _criteria(body: str) -> tuple[Criterion, ...]:
    """Use the first ``Befehl | Erwartet`` table outside fenced code blocks."""
    plain = _COMMENT.sub("", body)
    for table in _tables_outside_fences(plain):
        parsed = _table_criteria(table)
        if parsed is not None:
            return parsed
    return ()


def _tables_outside_fences(text: str) -> list[list[str]]:
    tables: list[list[str]] = []
    current: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            if current:
                tables.append(current)
                current = []
            continue
        if in_fence:
            continue
        if line.strip().startswith("|"):
            current.append(line)
            continue
        if current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _table_criteria(lines: Sequence[str]) -> tuple[Criterion, ...] | None:
    rows = [_split_row(line) for line in lines]
    header_at: int | None = None
    command_at = 0
    expected_at = 0
    for index, cells in enumerate(rows):
        labels = [_header(cell) for cell in cells]
        if "befehl" in labels and "erwartet" in labels:
            header_at = index
            command_at = labels.index("befehl")
            expected_at = labels.index("erwartet")
            break
    if header_at is None:
        return None
    found: list[Criterion] = []
    for cells in rows[header_at + 1 :]:
        if _is_separator(cells):
            continue
        command = _clean_cell(_at(cells, command_at))
        expected = _clean_cell(_at(cells, expected_at))
        if command and expected:
            found.append(Criterion(command, expected))
    return tuple(found)


def _split_row(line: str) -> list[str]:
    """Split a markdown row. ``\\|`` and a ``|`` inside backticks stay in the cell."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    cells: list[str] = []
    current: list[str] = []
    in_code = False
    index = 0
    while index < len(stripped):
        char = stripped[index]
        if char == "\\" and index + 1 < len(stripped) and stripped[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if char == "`":
            in_code = not in_code
            current.append(char)
            index += 1
            continue
        if char == "|" and not in_code:
            cells.append("".join(current).strip())
            current = []
            index += 1
            continue
        current.append(char)
        index += 1
    cells.append("".join(current).strip())
    if cells and cells[-1] == "":
        cells.pop()
    return cells


def _header(cell: str) -> str:
    return _clean_cell(cell).casefold().replace("*", "")


def _clean_cell(cell: str) -> str:
    """Drop every inline code span and keep the text inside it."""
    text = _COMMENT.sub("", cell).strip().strip("*").strip()
    previous = None
    while previous != text:
        previous = text
        text = _CODE_SPAN.sub(r"\1", text)
    return text.strip()


def _is_separator(cells: Sequence[str]) -> bool:
    usable = [cell for cell in cells if cell]
    return bool(usable) and all(_SEPARATOR.match(cell.replace(" ", "")) for cell in usable)


def _at(cells: Sequence[str], index: int) -> str:
    if index >= len(cells):
        return ""
    return cells[index]


def _row(
    criterion: Criterion,
    report: str,
    test_log: str,
    criteria: Sequence[Criterion],
    covered: Mapping[str, set[int]],
) -> ReviewRow:
    block = _blocks(test_log, [item.command for item in criteria]).get(criterion.command)
    if block is not None:
        red_at = _red_line(block)
        if red_at is not None:
            return ReviewRow(criterion.command, criterion.expected, f"Log:{red_at}", GAP_RED)
        expected_at = _expected_line(block, criterion.expected)
        if expected_at is not None:
            return ReviewRow(criterion.command, criterion.expected, f"Log:{expected_at}", GAP_NONE)
    paragraph = _command_text(report, criterion.command)
    valid = _valid_citation(paragraph, covered) if paragraph else None
    if valid is not None and _norm(criterion.expected) in _norm(paragraph):
        return ReviewRow(criterion.command, criterion.expected, valid, GAP_NONE)
    offered = _first_citation(paragraph) if paragraph else None
    if offered is not None and valid is None:
        return ReviewRow(criterion.command, criterion.expected, offered, GAP_NOT_IN_DIFF)
    if paragraph and _is_claim(paragraph):
        return ReviewRow(criterion.command, criterion.expected, EVIDENCE_MISSING, GAP_CLAIM)
    return ReviewRow(criterion.command, criterion.expected, EVIDENCE_MISSING, GAP_MISSING)


def _verdict(rows: Sequence[ReviewRow], log_red: bool) -> str:
    if log_red:
        return MISSED
    open_gaps = [row for row in rows if row.gap != GAP_NONE]
    if not open_gaps:
        return FULFILLED
    if len(open_gaps) < len(rows):
        return PARTIAL
    return MISSED


def _blocks(log: str, commands: Sequence[str]) -> dict[str, _Block]:
    raw = log.splitlines()
    ordered = sorted(set(commands), key=len, reverse=True)
    marks: list[tuple[int, str]] = []
    for index, line in enumerate(raw):
        stripped = _strip_prompt(line)
        for command in ordered:
            if stripped == command:
                marks.append((index, command))
                break
    blocks: dict[str, _Block] = {}
    for pos, (index, command) in enumerate(marks):
        if command in blocks:
            continue
        end = marks[pos + 1][0] if pos + 1 < len(marks) else len(raw)
        numbered = tuple((index + offset + 1, raw[index + offset]) for offset in range(end - index))
        blocks[command] = _Block(numbered)
    return blocks


def _strip_prompt(line: str) -> str:
    stripped = line.strip()
    if stripped.startswith("$ "):
        return stripped[2:].strip()
    return stripped


def _expected_line(block: _Block, expected: str) -> int | None:
    needle = _norm(expected)
    if not needle:
        return None
    for number, line in block.lines:
        if needle in _norm(line):
            return number
    if needle in _norm("\n".join(line for _, line in block.lines)):
        return block.lines[0][0]
    return None


def _red_line(block: _Block) -> int | None:
    for number, line in block.lines:
        if _RED.search(line):
            return number
    return None


def _is_claim(paragraph: str) -> bool:
    """A fulfilment word counts only when it is not negated by ``nicht``."""
    for match in _CLAIM.finditer(paragraph):
        prefix = paragraph[: match.start()].rstrip().casefold()
        if prefix.endswith("nicht"):
            continue
        return True
    return False


def _command_text(report: str, command: str) -> str:
    parts = [part.strip() for part in re.split(r"\n\s*\n", report) if command in part]
    return "\n".join(part for part in parts if part)


def _valid_citation(paragraph: str, covered: Mapping[str, set[int]]) -> str | None:
    for match in _CITE.finditer(paragraph):
        start = int(match.group(2))
        end = int(match.group(3)) if match.group(3) else start
        if end < start:
            continue
        lines = covered.get(match.group(1))
        if lines is not None and all(number in lines for number in range(start, end + 1)):
            return match.group(0)
    return None


def _first_citation(paragraph: str) -> str | None:
    match = _CITE.search(paragraph)
    if match is None:
        return None
    return match.group(0)


def _diff_lines(diff: str) -> dict[str, set[int]]:
    covered: dict[str, set[int]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[4:].strip().split("\t", 1)[0]
            if name.startswith("b/") or name.startswith("a/"):
                name = name[2:]
            current = None if name == "/dev/null" else name
            if current is not None:
                covered.setdefault(current, set())
            continue
        if current is None:
            continue
        hunk = _HUNK.match(line)
        if hunk is None:
            continue
        start = int(hunk.group(1))
        count = int(hunk.group(2)) if hunk.group(2) is not None else 1
        covered[current].update(range(start, start + count))
    return covered


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("`", "")).strip().casefold()


def _cell(value: str) -> str:
    return value.replace("|", "/").replace("\n", " ")


if __name__ == "__main__":
    raise SystemExit(main())
