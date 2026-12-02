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
_CUSTOM_RULES = {
    "leftover-ipv4",
    "leftover-email",
    "leftover-drive-link",
    "leftover-doc-id",
    "leftover-doc-path",
}
_UV_VERSION = "0.13.10"
_UV_SHA256 = "bf65ac1a0af10f92c522d91ac096c7c0a39657647b155577e7836c2cbbb4526c"


def _require_gitleaks() -> None:
    if shutil.which("gitleaks") is not None:
        return
    message = "gitleaks is not installed"
    if os.environ.get("RULE_GATE_REQUIRE_GITLEAKS") == "1":
        pytest.fail(message)
    pytest.skip(message)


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


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _fake_token() -> str:
    """Token-shaped value built at runtime so the source has no literal secret."""
    prefix = "gh" + "p_"
    parts = ("NotA", "Real", "Secr", "etFo", "rRul", "eGat", "ePro", "ofOn", "ly01")
    body = "".join(parts)
    if len(body) != 36 or not body.isalnum():
        raise RuntimeError("fake token body drifted")
    return prefix + body


def _fake_doc_id() -> str:
    """Obvious fake document id, assembled so the source has no literal id.

    The pieces are not a straight alphabet. The default gitleaks stopword
    would hide that sequence inside the matched secret.
    """
    parts = ("1FAK", "Edoc", "IDxx", "Rule", "Gate", "0000", "1111", "fake", "XXXX")
    body = "".join(parts)
    if len(body) != 36 or re.fullmatch(r"[A-Za-z0-9_-]+", body) is None:
        raise RuntimeError("fake document id drifted")
    if "abcdefghijklmnopqrstuvwxyz" in body.lower():
        raise RuntimeError("fake document id drifted")
    return body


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


def _rule_ids(repo: Path, base: str, report: Path) -> set[str]:
    result = _scan(repo, base, report)
    if result.returncode == 0:
        return set()
    assert result.returncode == 1, result.stderr
    payload = json.loads(report.read_text(encoding="utf-8"))
    return {str(item["RuleID"]) for item in payload}


def _assert_rules(repo: Path, base: str, report: Path, expected: set[str]) -> None:
    found = _rule_ids(repo, base, report)
    assert expected <= found
    assert found.isdisjoint(_CUSTOM_RULES - expected)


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
    doc_rule = next(rule for rule in parsed["rules"] if rule["id"] == "leftover-doc-id")
    assert "[\"']" in doc_rule["regex"]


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
    """Each custom rule must fire on its own sample, including quoted assignments."""
    _require_gitleaks()
    doc = _fake_doc_id()
    cases = (
        ("ipv4.txt", "addr " + ".".join(("10", "1", "2", "3")) + "\n", "leftover-ipv4"),
        ("mail.txt", "mail " + "user" + "@" + "example.net" + "\n", "leftover-email"),
        (
            "drive.txt",
            "link " + "https://" + "drive.google.com" + "/open/" + ("FAKE" * 4) + "\n",
            "leftover-drive-link",
        ),
        ("path.txt", "see " + "/d/" + ("FAKE" * 4) + "\n", "leftover-doc-path"),
        ("plain.txt", "doc id: " + ("FAKE" * 4) + "\n", "leftover-doc-id"),
        ("eq.txt", "document-id=" + ("FAKE" * 4) + "\n", "leftover-doc-id"),
        ("assign.py", 'doc_id = "' + doc + '"\n', "leftover-doc-id"),
        ("assign.json", '"document_id": "' + doc + '"\n', "leftover-doc-id"),
        ("assign.toml", "file_id = '" + doc + "'\n", "leftover-doc-id"),
        ("assign.yaml", "'file_id': '" + doc + "'\n", "leftover-doc-id"),
        ("drive.yaml", 'drive_id: "' + doc + '"\n', "leftover-doc-id"),
    )
    repo = tmp_path / "repo"
    parent = _init_repo(repo)
    for name, text, rule in cases:
        _commit(repo, name, text, "add one sample")
        _assert_rules(repo, parent, tmp_path / (name + ".json"), {rule})
        parent = _head(repo)


def test_allowlist_does_not_hide_neighbors_or_lookalikes(tmp_path: Path) -> None:
    """Allowlisted values stay quiet. A neighbor or a lookalike domain still fires."""
    _require_gitleaks()
    repo = tmp_path / "repo"
    parent = _init_repo(repo)
    doc_mail = "user" + "@" + "example.com"
    other_mail = "user" + "@" + "example.net"
    subdomain = "user" + "@" + "mail.example.com"
    prefix = "user" + "@" + "notexample.com"
    suffix = "user" + "@" + "example.com.evil.test"
    doc_ip = ".".join(("192", "0", "2", "1"))
    other_ip = ".".join(("10", "1", "2", "3"))
    red = (
        ("same-line-mail.txt", doc_mail + " " + other_mail + "\n", "leftover-email"),
        ("subdomain.txt", subdomain + "\n", "leftover-email"),
        ("lookalike-prefix.txt", prefix + "\n", "leftover-email"),
        ("lookalike-suffix.txt", suffix + "\n", "leftover-email"),
        ("same-line-ip.txt", doc_ip + " " + other_ip + "\n", "leftover-ipv4"),
    )
    for name, text, rule in red:
        _commit(repo, name, text, "add a sample that must stay visible")
        found = _rule_ids(repo, parent, tmp_path / (name + ".json"))
        assert rule in found
        parent = _head(repo)

    green = (
        ("only-doc-mail.txt", "contact " + doc_mail + " today\n"),
        ("only-doc-org.txt", "contact " + "user" + "@" + "example.org" + "\n"),
        ("only-doc-ip.txt", "net " + doc_ip + "\n"),
        ("short-id.txt", "file_id = " + '"tiny"' + "\n"),
        ("bare-label.txt", "the document_id field is unset\n"),
    )
    for name, text in green:
        _commit(repo, name, text, "add an allowlisted sample")
        result = _scan(repo, parent)
        assert result.returncode == 0, result.stderr
        parent = _head(repo)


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


def test_required_gitleaks_does_not_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.delenv("RULE_GATE_REQUIRE_GITLEAKS", raising=False)
    with pytest.raises(pytest.skip.Exception, match="gitleaks is not installed"):
        _require_gitleaks()
    monkeypatch.setenv("RULE_GATE_REQUIRE_GITLEAKS", "1")
    with pytest.raises(pytest.fail.Exception, match="gitleaks is not installed"):
        _require_gitleaks()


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
    setup = next(step for step in job["steps"] if step["uses"].startswith("astral-sh/setup-uv@"))
    assert setup["with"]["version"] == _UV_VERSION
    assert setup["with"]["checksum"] == _UV_SHA256
    assert setup["with"]["enable-cache"] is False
    install = next(step for step in job["steps"] if step.get("name") == "Install gitleaks")
    script = install["run"]
    assert "${RUNNER_TEMP}/gitleaks" in script
    assert "HOME" not in script
    assert "sha256sum --check --strict" in script
    pytest_step = next(
        step
        for step in job["steps"]
        if step.get("run") == "uv run pytest tests/unit/test_rule_gate.py"
    )
    assert pytest_step["env"]["RULE_GATE_REQUIRE_GITLEAKS"] == "1"
    names = [step.get("name") for step in job["steps"]]
    assert names.index("Install gitleaks") < names.index("Run gitleaks unit tests")
    gate = next(step for step in job["steps"] if step.get("run") == "make gate")
    assert gate["env"]["BASE"] == "${{ github.event.pull_request.base.sha }}"
