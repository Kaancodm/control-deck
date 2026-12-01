"""Rule gate: gitleaks on a throwaway repository, and the pull-request workflow."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / ".gitleaks.toml"
WORKFLOW = ROOT / ".github" / "workflows" / "rule-gate.yml"
_SHA = re.compile(r"^[0-9a-f]{40}$")
_USE_LINE = re.compile(r"@[0-9a-f]{40}\s+#\s+v\d+\.\d+\.\d+\s*$")
_FORBIDDEN = (
    "pull_request_target",
    "gitleaks-action",
    "tj-actions/changed-files",
    "trufflehog",
)


def _require_gitleaks() -> None:
    if shutil.which("gitleaks") is None:
        pytest.skip("gitleaks is not installed")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo(repo: Path) -> str:
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "gate-test" + "@" + "example.com")
    _git(repo, "config", "user.name", "Rule Gate Test")
    (repo / "README.md").write_text("clean baseline\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _commit(repo: Path, name: str, text: str, message: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)


def _fake_token() -> str:
    """Token-shaped value built at runtime so the source has no literal secret."""
    prefix = "gh" + "p_"
    parts = ("NotA", "Real", "Secr", "etFo", "rRul", "eGat", "ePro", "ofOn", "ly01")
    body = "".join(parts)
    if len(body) != 36 or not body.isalnum():
        raise RuntimeError("fake token body drifted")
    return prefix + body


def _scan(repo: Path, base: str, report: Path | None = None) -> subprocess.CompletedProcess[str]:
    command = [
        "gitleaks",
        "git",
        f"--log-opts={base}..HEAD",
        "--config",
        str(CONFIG),
        "--redact",
    ]
    if report is not None:
        command.extend(["--report-format", "json", "--report-path", str(report)])
    return subprocess.run(
        command,
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def test_config_extends_defaults_and_reuses_gap_rules() -> None:
    text = CONFIG.read_text(encoding="utf-8")
    parsed = tomllib.loads(text)
    assert parsed["extend"]["useDefault"] is True
    ids = {rule["id"] for rule in parsed["rules"]}
    assert ids == {
        "leftover-ipv4",
        "leftover-email",
        "leftover-drive-link",
        "leftover-doc-id",
        "leftover-doc-path",
    }
    for phrase in (
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "127.0.0.1",
        "0.0.0.0",
        "example.com",
        "example.org",
        "uv.lock",
    ):
        assert phrase in text


def test_clean_commit_passes_and_fake_token_fails(tmp_path: Path) -> None:
    _require_gitleaks()
    repo = tmp_path / "repo"
    base = _init_repo(repo)
    clean = "\n".join(
        (
            "net " + ".".join(("192", "0", "2", "1")),
            "net " + ".".join(("198", "51", "100", "20")),
            "net " + ".".join(("203", "0", "113", "5")),
            "net " + ".".join(("127", "0", "0", "1")),
            "net " + ".".join(("0", "0", "0", "0")),
            "mail " + "user" + "@" + "example.com",
            "mail " + "user" + "@" + "example.org",
        )
    )
    _commit(repo, "notes.txt", clean + "\n", "add documentation values")
    green = _scan(repo, base)
    assert green.returncode == 0, green.stderr

    _commit(repo, "leak.txt", "token=" + _fake_token() + "\n", "add a fake token")
    red = _scan(repo, base)
    assert red.returncode == 1


def test_custom_rules_flag_values_outside_the_allowlist(tmp_path: Path) -> None:
    _require_gitleaks()
    repo = tmp_path / "repo"
    base = _init_repo(repo)
    sample = "\n".join(
        (
            "addr " + ".".join(("10", "1", "2", "3")),
            "mail " + "user" + "@" + "example.net",
            "link " + "https://" + "docs.google.com" + "/document/d/" + ("FAKE" * 4),
            "doc id: " + ("FAKE" * 4),
        )
    )
    _commit(repo, "sample.txt", sample + "\n", "add samples outside the allowlist")
    report = tmp_path / "report.json"
    result = _scan(repo, base, report)
    assert result.returncode == 1, result.stderr
    rules = {item["RuleID"] for item in json.loads(report.read_text(encoding="utf-8"))}
    assert "leftover-ipv4" in rules
    assert "leftover-email" in rules
    assert "leftover-drive-link" in rules
    assert "leftover-doc-id" in rules or "leftover-doc-path" in rules


def test_generated_lockfile_does_not_fail_the_gate(tmp_path: Path) -> None:
    _require_gitleaks()
    repo = tmp_path / "repo"
    base = _init_repo(repo)
    _commit(repo, "uv.lock", "checksum = " + _fake_token() + "\n", "add a generated lock")
    result = _scan(repo, base)
    assert result.returncode == 0, result.stderr


def test_make_gate_rejects_a_missing_gitleaks(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    make = shutil.which("make")
    git = shutil.which("git")
    python = shutil.which("python3")
    if not uv or not make or not git or not python:
        pytest.skip("uv, make, git, or python3 is not installed")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, source in (("uv", uv), ("git", git), ("python3", python), ("python", python)):
        (bindir / name).symlink_to(source)
    env = os.environ.copy()
    env["PATH"] = str(bindir)
    env.pop("BASE", None)
    result = subprocess.run(
        [make, "gate"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "gitleaks is not installed" in result.stderr


def test_workflow_is_a_read_only_pull_request_gate() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    for banned in _FORBIDDEN:
        assert banned not in text
    for line in text.splitlines():
        if "uses:" in line:
            assert _USE_LINE.search(line), line

    loaded = yaml.safe_load(text)
    trigger = loaded.get(True, loaded.get("on"))
    assert list(trigger) == ["pull_request"]
    assert loaded["permissions"] == {"contents": "read"}
    assert loaded["concurrency"]["cancel-in-progress"] is True
    assert loaded["concurrency"]["group"] == "rule-gate-${{ github.event.pull_request.number }}"

    jobs = loaded["jobs"]
    assert set(jobs) == {"rule-gate"}
    job = jobs["rule-gate"]
    assert "permissions" not in job
    uses = [step["uses"] for step in job["steps"] if "uses" in step]
    assert uses
    for value in uses:
        owner, _, pinned = value.partition("@")
        assert "/" in owner
        assert _SHA.fullmatch(pinned)

    checkout = next(step for step in job["steps"] if step["uses"].startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False
    gate = next(step for step in job["steps"] if step.get("run") == "make gate")
    assert gate["env"]["BASE"] == "${{ github.event.pull_request.base.sha }}"
