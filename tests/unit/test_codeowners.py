"""The rule gate stays owned by one GitHub account.

GitHub applies the last matching CODEOWNERS pattern. A directory pattern
matches paths inside that directory. An unanchored pattern matches at any
depth. This file checks the real .github/CODEOWNERS against those rules.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODEOWNERS = ROOT / ".github" / "CODEOWNERS"
OWNER = "@Kaancodm"

# GitHub usernames and org or team slugs: 1-39 characters, inner hyphens only.
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
_OWNER = re.compile(rf"^@{_NAME}(?:/{_NAME})?$")
# A path segment may contain dots (.github, file.toml) but not be "." or "..".
_SEGMENT = r"(?!\.\.?($|/))[A-Za-z0-9._-]+"
_EXACT_PATH = re.compile(rf"^/(?:{_SEGMENT}/)*{_SEGMENT}$")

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

# Real trees whose new files must still resolve to the owner. Exact lines in
# CODEOWNERS do not cover a file that appears later.
_OWNED_TREES = (
    ROOT / ".github" / "workflows",
    ROOT / "prompts",
)


def _compile(body: str) -> re.Pattern[str]:
    """Compile one slash-separated pattern body to a full-match expression.

    A double star crosses directories. ``**/`` matches zero directories, so
    ``a/**/b`` matches ``a/b``. A single star or question mark stays inside
    one path segment.
    """
    pieces: list[str] = []
    index = 0
    while index < len(body):
        if body.startswith("**/", index):
            # The slash before "**" is already in the pattern. This optional
            # group adds further directories and may add none.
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


def _is_glob(body: str) -> bool:
    return "*" in body or "?" in body


def _matches(pattern: str, path: str) -> bool:
    """Return whether a CODEOWNERS pattern matches a root-anchored path.

    A trailing slash marks a directory. It does not anchor the pattern:
    ``docs/`` matches ``docs`` at any depth. A pattern with no glob matches
    that path and everything inside it, with or without a trailing slash.
    """
    target = path[1:] if path.startswith("/") else path
    directory = pattern.endswith("/")
    body = pattern[:-1] if directory else pattern
    if body.startswith("/"):
        anchored = True
        body = body[1:]
    else:
        anchored = "/" in body
    if not body:
        return False
    if not _is_glob(body):
        if anchored:
            return target == body or target.startswith(body + "/")
        nested = re.escape(body)
        return re.fullmatch(rf"(?:.+/)?{nested}(?:/.*)?", target) is not None
    if not anchored:
        body = "**/" + body
    if directory:
        body = body + "/**"
    return _compile(body).fullmatch(target) is not None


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


def _reserved_ignore_is_absent(path: Path) -> bool:
    """Return whether the reserved ignore file was never created.

    ``exists`` follows symlinks and is false for a broken one, which would
    hide a path that is already there. ``lexists`` keeps that path visible.
    """
    return not os.path.lexists(path)


def test_rule_gate_paths_are_owned_by_kaancodm() -> None:
    rules = _parsed()
    for path in GATE_PATHS:
        assert _owners_for(path, rules) == (OWNER,), path


def test_parsed_rules_are_exactly_the_gate_paths() -> None:
    """The file lists the gate paths and nothing else.

    A directory rule placed before an exact path loses on last-match, so the
    ownership check stays green. The parsed list itself must be the gate paths,
    each owned by the one account. The self-rule is the last gate path.
    """
    rules = _parsed()
    patterns = [pattern for pattern, _owners in rules]
    assert patterns == list(GATE_PATHS)
    for pattern, owners in rules:
        assert owners == (OWNER,), pattern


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


def test_exact_path_rejects_dot_segments() -> None:
    assert _EXACT_PATH.fullmatch("/.github/workflows/ci.yml")
    assert _EXACT_PATH.fullmatch("/.gitleaks.toml")
    assert _EXACT_PATH.fullmatch("/prompts/claude.md")
    for pattern in (
        "/prompts/../claude.md",
        "/./prompts/claude.md",
        "/prompts/./claude.md",
        "/../prompts/claude.md",
        "/prompts/..",
        "/.",
        "/..",
    ):
        assert _EXACT_PATH.fullmatch(pattern) is None, pattern


def test_named_files_exist_except_the_reserved_ignore_file() -> None:
    for pattern, _owners in _parsed():
        file = ROOT / pattern.lstrip("/")
        if pattern == "/.gitleaksignore" and _reserved_ignore_is_absent(file):
            continue
        assert file.is_file(), pattern


def test_broken_ignore_symlink_is_not_treated_as_absent(tmp_path: Path) -> None:
    link = tmp_path / ".gitleaksignore"
    link.symlink_to(tmp_path / "missing-target")
    assert link.exists() is False
    assert _reserved_ignore_is_absent(link) is False


def test_files_under_workflows_and_prompts_are_owned_by_kaancodm() -> None:
    rules = _parsed()
    seen = False
    for folder in _OWNED_TREES:
        for file in sorted(folder.rglob("*")):
            if file.is_dir() and not file.is_symlink():
                continue
            seen = True
            rel = "/" + file.relative_to(ROOT).as_posix()
            assert _owners_for(rel, rules) == (OWNER,), rel
    assert seen


def test_later_directory_rule_overrides_a_gate_path() -> None:
    prompts = [
        ("/prompts/claude.md", (OWNER,)),
        ("/prompts", ("@other-owner",)),
    ]
    assert _owners_for("/prompts/claude.md", prompts) == ("@other-owner",)
    workflows = [
        ("/.github/workflows/ci.yml", (OWNER,)),
        ("/.github/workflows", ("@other-owner",)),
    ]
    assert _owners_for("/.github/workflows/ci.yml", workflows) == ("@other-owner",)
    assert _owners_for("/.github/workflows/rule-gate.yml", workflows) == ("@other-owner",)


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


def test_directory_pattern_without_slash_matches_contents() -> None:
    rules = [("/prompts", (OWNER,)), ("/.github/workflows", (OWNER,))]
    assert _owners_for("/prompts/claude.md", rules) == (OWNER,)
    assert _owners_for("/prompts/extra/note.md", rules) == (OWNER,)
    assert _owners_for("/other/prompts/claude.md", rules) is None
    assert _owners_for("/.github/workflows/ci.yml", rules) == (OWNER,)
    assert _owners_for("/.github/workflows/rule-gate.yml", rules) == (OWNER,)
    assert _owners_for("/.github/other/ci.yml", rules) is None


def test_unanchored_trailing_slash_matches_at_any_depth() -> None:
    rules = [("docs/", ("@other-owner",))]
    assert _owners_for("/docs/guide.md", rules) == ("@other-owner",)
    assert _owners_for("/nested/docs/guide.md", rules) == ("@other-owner",)
    assert _owners_for("/a/b/docs/c/d.md", rules) == ("@other-owner",)
    assert _owners_for("/docs-extra/guide.md", rules) is None
    assert _owners_for("/documentation/guide.md", rules) is None


def test_double_star_between_slashes_matches_zero_directories() -> None:
    rules = [("a/**/b", (OWNER,))]
    assert _owners_for("/a/b", rules) == (OWNER,)
    assert _owners_for("/a/x/b", rules) == (OWNER,)
    assert _owners_for("/a/x/y/b", rules) == (OWNER,)
    assert _owners_for("/a/c", rules) is None
    assert _owners_for("/b", rules) is None
    assert _owners_for("/xa/b", rules) is None
