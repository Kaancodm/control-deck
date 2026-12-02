"""The rule gate stays owned by one GitHub account.

GitHub applies the last matching CODEOWNERS pattern. This file checks the
real .github/CODEOWNERS and the match order a later glob would use.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODEOWNERS = ROOT / ".github" / "CODEOWNERS"
OWNER = "@Kaancodm"

# GitHub usernames and org or team slugs: 1-39 characters, inner hyphens only.
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
_OWNER = re.compile(rf"^@{_NAME}(?:/{_NAME})?$")
_EXACT_PATH = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+$")

# Paths whose edit can change or skip the gate, the rule files check_rules.py
# reads, and this test. /.gitleaksignore is reserved before the file exists.
GATE_PATHS = (
    "/.github/workflows/rule-gate.yml",
    "/.github/workflows/ci.yml",
    "/.gitleaks.toml",
    "/.gitleaksignore",
    "/scripts/check_rules.py",
    "/Makefile",
    "/tests/unit/test_rule_gate.py",
    "/tests/unit/test_check_rules.py",
    "/tests/unit/test_codeowners.py",
    "/CLAUDE.md",
    "/COORDINATION.md",
    "/prompts/claude.md",
    "/prompts/gemini.md",
    "/prompts/grok.md",
    "/prompts/hermes.md",
    "/.github/CODEOWNERS",
)


def _compile(body: str) -> re.Pattern[str]:
    """Compile one slash-separated pattern body to a full-match expression.

    A double star crosses directories. A single star or question mark stays
    inside one path segment.
    """
    pieces: list[str] = []
    index = 0
    while index < len(body):
        if body.startswith("**/", index):
            pieces.append("(?:.+/)?")
            index += 3
            continue
        if body.startswith("**", index):
            pieces.append(".*")
            index += 2
            continue
        char = body[index]
        if char == "*":
            pieces.append("[^/]*")
        elif char == "?":
            pieces.append("[^/]")
        else:
            pieces.append(re.escape(char))
        index += 1
    return re.compile("".join(pieces) + r"\Z")


def _matches(pattern: str, path: str) -> bool:
    """Return whether a CODEOWNERS pattern matches a root-anchored path."""
    if pattern.endswith("/"):
        pattern = pattern + "**"
    target = path[1:] if path.startswith("/") else path
    if pattern.startswith("/"):
        return _compile(pattern[1:]).fullmatch(target) is not None
    if "/" in pattern:
        return _compile(pattern).fullmatch(target) is not None
    name = target.rsplit("/", 1)[-1]
    return _compile(pattern).fullmatch(name) is not None


def _rules(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """Return pattern and owners for every active CODEOWNERS line."""
    rules: list[tuple[str, tuple[str, ...]]] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        pattern, owners = parts[0], tuple(parts[1:])
        assert owners, f"line {line_no} has no owner"
        for owner in owners:
            assert _OWNER.fullmatch(owner), f"line {line_no} has invalid owner {owner}"
        rules.append((pattern, owners))
    assert rules, "CODEOWNERS has no rules"
    return rules


def _owners_for(path: str, rules: list[tuple[str, tuple[str, ...]]]) -> tuple[str, ...] | None:
    """Resolve ownership. The last matching pattern wins."""
    found: tuple[str, ...] | None = None
    for pattern, owners in rules:
        if _matches(pattern, path):
            found = owners
    return found


def _parsed() -> list[tuple[str, tuple[str, ...]]]:
    return _rules(CODEOWNERS.read_text(encoding="utf-8"))


def test_rule_gate_paths_are_owned_by_kaancodm() -> None:
    rules = _parsed()
    for path in GATE_PATHS:
        assert _owners_for(path, rules) == (OWNER,), path


def test_codeowners_covers_itself_and_the_self_rule_is_last() -> None:
    rules = _parsed()
    pattern, owners = rules[-1]
    assert pattern == "/.github/CODEOWNERS"
    assert owners == (OWNER,)
    assert _owners_for("/.github/CODEOWNERS", rules) == (OWNER,)


def test_every_owner_token_is_a_user_or_team() -> None:
    text = CODEOWNERS.read_text(encoding="utf-8")
    active = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert active
    _rules(text)


def test_patterns_are_exact_anchored_paths() -> None:
    for pattern, _owners in _parsed():
        assert _EXACT_PATH.fullmatch(pattern), pattern
        assert "*" not in pattern
        assert "?" not in pattern


def test_named_files_exist_except_the_reserved_ignore_file() -> None:
    for path in GATE_PATHS:
        file = ROOT / path.lstrip("/")
        if path == "/.gitleaksignore" and not file.exists():
            continue
        assert file.is_file(), path


def test_last_match_wins_when_a_later_glob_matches() -> None:
    rules = [
        ("/.gitleaks.toml", (OWNER,)),
        ("*", ("@other-owner",)),
    ]
    assert _owners_for("/.gitleaks.toml", rules) == ("@other-owner",)
    assert _owners_for("/scripts/check_rules.py", rules) == ("@other-owner",)


def test_anchored_makefile_does_not_match_a_nested_makefile() -> None:
    rules = [("/Makefile", (OWNER,))]
    assert _owners_for("/Makefile", rules) == (OWNER,)
    assert _owners_for("/scripts/Makefile", rules) is None
