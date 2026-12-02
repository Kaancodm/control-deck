"""G0b guards: credential columns, CLI login files, example placeholders, key material.

Digest columns that are allowed because they do not store raw credentials:
``ui_sessions.token_hash``, ``ui_sessions.csrf_hash``, and
``ui_sessions.password_fingerprint``.

``settings.key`` and ``idempotency_key`` are lookup names, not credential columns.
Token prefixes follow ``app/privacy/scanner.py``. This file does not copy
``.gitleaks.toml``.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from alembic import command
from app.db.config import DatabaseConfigurationError, get_test_database_url
from app.db.settings import RunnerSettingsError, update_settings

ROOT = Path(__file__).resolve().parents[2]

# Exact table.column names from the SQLAlchemy models and Alembic schema.
HASH_COLUMNS = frozenset(
    {
        "ui_sessions.token_hash",
        "ui_sessions.csrf_hash",
        "ui_sessions.password_fingerprint",
    }
)
IDENTIFIER_COLUMNS = frozenset(
    {
        "settings.key",
        "assistant_order_keys.idempotency_key",
        "channel_receipts.idempotency_key",
    }
)

_SECRET_NAME = re.compile(
    r"(?i)(?:^|_)(?:token|secret|password|passwd|pwd|api_key|apikey|"
    r"credential|credentials|csrf|private_key|access_key|secret_key|"
    r"auth_token|refresh_token|cookie|bearer|oauth|key)(?:_|$)"
)
_TABLE_ANCHOR = re.compile(
    r"""(?P<kind>__tablename__\s*=|\b(?:Table|create_table|add_column)\()\s*"""
    r"""["'](?P<name>[A-Za-z_][A-Za-z0-9_]*)["']"""
)
_COLUMN_ANCHOR = re.compile(r"""\bColumn\(\s*["'](?P<name>[A-Za-z_][A-Za-z0-9_]*)["']""")
_MAPPED_ANCHOR = re.compile(
    r"(?m)^[ \t]+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*:\s*Mapped\b[^\n]*\bmapped_column\b"
)
# Legitimate Path.home / expanduser / .ssh/ reads in app/. There are none.
# Add a ``relative/path.py:symbol`` entry only with the reason in a comment.
_HOME_PATH_ALLOWLIST: dict[str, str] = {}
_HOME_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("path_home", re.compile(r"\bPath\.home\s*\(")),
    ("expanduser", re.compile(r"\bexpanduser\s*\(")),
    ("ssh_dir", re.compile(r"\.ssh/")),
)
_SYMBOL = re.compile(r"^\s*(?:async\s+def|def|class)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\b")
_CLI_LOGIN = re.compile(
    "|".join(
        (
            r"""\.codex['"\\/\s]+auth\.json""",
            r"""\.config['"\\/\s]+gh['"\\/\s]+hosts\.yml""",
            r"""[/\\]gh[/\\]hosts\.yml""",
            r"""\.claude['"\\/\s]+(?:credentials|auth\.json)""",
            r"""\.claude\.json""",
            r"""(?:^|[/\\'"])\.netrc(?:$|[/\\'"])""",
            r"""\.aws[/\\]credentials""",
            r"""application_default_credentials\.json""",
            r"""gcloud[/\\](?:application_default_credentials|credentials)""",
            r"""\bkeyring\.(?:get_password|get_credential)\b""",
            r"""\bimport\s+keyring\b""",
        )
    ),
    re.IGNORECASE,
)
_ASSIGNMENT = re.compile(r"^(?:export\s+)?(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>.*?)\s*$")
_YAML_ASSIGN = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?P<value>.*?)\s*$")
_PLACEHOLDER = re.compile(
    r"(?i)^(?:none|null|changeme|change[-_]me|placeholder|example|fake|xxx+|"
    r"todo|replace[-_]?me|your[-_][A-Za-z0-9_-]+|<[^>\n]+>|\$\{[^}\n]+\})$"
)
# Same private-key header and token prefixes as app/privacy/scanner.py.
_KEY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN (?:(?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY|"
            r"PGP PRIVATE KEY BLOCK)-----|"
            r"---- BEGIN SSH2 (?:ENCRYPTED )?PRIVATE KEY ----"
        ),
    ),
    (
        "aws_access_key",
        re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"),
    ),
    (
        "github_token",
        re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{16,512}"),
    ),
    (
        "provider_api_key",
        re.compile(r"(?<![A-Za-z0-9_])sk-[A-Za-z0-9_-]{12,512}"),
    ),
    (
        "slack_token",
        re.compile(r"(?<![A-Za-z0-9_])xox[bpa]-[A-Za-z0-9-]{12,512}"),
    ),
    (
        "google_api_key",
        re.compile(r"(?<![A-Za-z0-9_])AIza[A-Za-z0-9_-]{12,512}"),
    ),
    (
        "huggingface_token",
        re.compile(r"(?<![A-Za-z0-9_])hf_[A-Za-z0-9]{12,512}"),
    ),
    (
        "gitlab_token",
        re.compile(r"(?<![A-Za-z0-9_])glpat-[A-Za-z0-9_-]{12,512}"),
    ),
    (
        "stripe_key",
        re.compile(r"(?<![A-Za-z0-9_])sk_(?:live|test)_[A-Za-z0-9]{12,512}"),
    ),
    (
        "tailscale_token",
        re.compile(r"(?<![A-Za-z0-9_])tskey-(?:auth-|api-)?[A-Za-z0-9_-]{12,512}"),
    ),
    (
        "xai_api_key",
        re.compile(r"(?<![A-Za-z0-9_])xai-[A-Za-z0-9_-]{12,512}"),
    ),
)
_FIXTURE_PREFIXES = ("tests/", "benchmarks/")
_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".idea",
    "htmlcov",
    "site-packages",
}
_PG_TRACKED = re.compile(
    r"(?:^|/)(?:pgdata|pgtest)(?:/|$)|(?:^|/)PG_VERSION$|(?:^|/)postmaster\.pid$|"
    r"(?:^|/)pg_wal(?:/|$)|(?:^|/).*?\.dump$|\.sql\.gz$"
)


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        capture_output=True,
        text=True,
    )


def _schema_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for folder in ("app", "alembic"):
        base = root / folder
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if path.is_file() and "__pycache__" not in path.parts:
                files.append(path)
    return files


def secretish_columns(root: Path) -> set[str]:
    """Return secret-ish ``table.column`` names declared under ``root``."""
    found: set[str] = set()
    for path in _schema_files(root):
        text = path.read_text(encoding="utf-8")
        events: list[tuple[int, str, str]] = []
        for match in _TABLE_ANCHOR.finditer(text):
            events.append((match.start(), "table", match.group("name")))
        for match in _COLUMN_ANCHOR.finditer(text):
            events.append((match.start(), "column", match.group("name")))
        for match in _MAPPED_ANCHOR.finditer(text):
            events.append((match.start(), "column", match.group("name")))
        table = ""
        for _, kind, name in sorted(events):
            if kind == "table":
                table = name
            elif table and _SECRET_NAME.search(name):
                found.add(f"{table}.{name}")
    return found


def unexpected_secret_columns(root: Path) -> list[str]:
    """Secret-ish columns that are neither digests nor lookup names."""
    allowed = HASH_COLUMNS | IDENTIFIER_COLUMNS
    return sorted(secretish_columns(root) - allowed)


def _upgrade_test_database() -> str:
    """Migrate ``DECK_TEST_DATABASE_URL`` and return it. Refuses a non-_test name."""
    url = get_test_database_url()
    previous = os.environ.get("DECK_ALEMBIC_TARGET")
    os.environ["DECK_ALEMBIC_TARGET"] = "test"
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    finally:
        if previous is None:
            os.environ.pop("DECK_ALEMBIC_TARGET", None)
        else:
            os.environ["DECK_ALEMBIC_TARGET"] = previous
    return url


def secretish_columns_in_database(url: str) -> set[str]:
    """Return secret-ish ``table.column`` names from the public schema."""
    database_name = make_url(url).database or ""
    if not database_name.endswith("_test"):
        raise DatabaseConfigurationError(
            f"refusing to read database {database_name!r}; name must end with '_test'"
        )
    engine = create_engine(url)
    statement = text(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public'"
    )
    found: set[str] = set()
    try:
        with engine.connect() as connection:
            rows = connection.execute(statement)
            for table_name, column_name in rows:
                if _SECRET_NAME.search(str(column_name)):
                    found.add(f"{table_name}.{column_name}")
    finally:
        engine.dispose()
    return found


def _enclosing_symbol(lines: list[str], index: int) -> str:
    for cursor in range(index, -1, -1):
        match = _SYMBOL.match(lines[cursor])
        if match is not None:
            return match.group("name")
    return "<module>"


def home_or_ssh_reads(root: Path) -> list[str]:
    """Return ``app/`` ``path:symbol:rule`` hits for home-directory or SSH reads.

    Entries in ``_HOME_PATH_ALLOWLIST`` are omitted. The mapping values are the
    reasons those symbols may touch a home directory.
    """
    app = root / "app"
    if not app.is_dir():
        return []
    hits: list[str] = []
    for path in sorted(app.rglob("*.py")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        rel = path.relative_to(root).as_posix()
        for index, line in enumerate(lines):
            symbol = _enclosing_symbol(lines, index)
            if f"{rel}:{symbol}" in _HOME_PATH_ALLOWLIST:
                continue
            for rule, pattern in _HOME_RULES:
                if pattern.search(line):
                    hits.append(f"{rel}:{symbol}:{rule}")
    return sorted(hits)


def cli_login_reads(root: Path) -> list[str]:
    """Return ``app/`` lines that read a CLI credential store."""
    app = root / "app"
    if not app.is_dir():
        return []
    hits: list[str] = []
    for path in sorted(app.rglob("*.py")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), start=1):
            if _CLI_LOGIN.search(line):
                hits.append(f"{path.relative_to(root).as_posix()}:{number}")
    return hits


def _is_example(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(".example") or name.endswith(".sample") or name.startswith("sample.")


def _example_files(root: Path) -> list[Path]:
    found: list[Path] = []
    if not root.is_dir():
        return found
    for path in root.rglob("*"):
        if not path.is_file() or any(part in _SKIP_DIRS for part in path.parts):
            continue
        if _is_example(path):
            found.append(path)
    return found


def _is_placeholder(value: str) -> bool:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    if text == "" or "FAKE" in text:
        return True
    return _PLACEHOLDER.fullmatch(text) is not None


def example_secret_values(root: Path) -> list[str]:
    """Return example assignments whose secret-ish keys are not placeholders."""
    hits: list[str] = []
    for path in _example_files(root):
        text = path.read_text(encoding="utf-8")
        for number, raw in enumerate(text.splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = _ASSIGNMENT.match(line) or _YAML_ASSIGN.match(line)
            if match is None or _SECRET_NAME.search(match.group("key")) is None:
                continue
            if _is_placeholder(match.group("value")):
                continue
            rel = path.relative_to(root).as_posix()
            hits.append(f"{rel}:{number}:{match.group('key')}")
    return hits


def _tracked(root: Path) -> list[str]:
    if (root / ".git").exists():
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            check=True,
            capture_output=True,
        )
        return [item for item in result.stdout.decode("utf-8").split("\0") if item]
    found: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file() or any(part in _SKIP_DIRS for part in path.parts):
            continue
        found.append(path.relative_to(root).as_posix())
    return found


def key_pattern_hits(root: Path) -> list[str]:
    """Return tracked files outside fixture paths that contain key material."""
    hits: list[str] = []
    for rel in _tracked(root):
        if rel.startswith(_FIXTURE_PREFIXES):
            continue
        path = root / rel
        if not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            for rule, pattern in _KEY_PATTERNS:
                if pattern.search(line):
                    hits.append(f"{rel}:{number}:{rule}")
                    break
    return hits


def test_schema_columns_hold_no_credentials(tmp_path: Path) -> None:
    assert secretish_columns(ROOT) == HASH_COLUMNS | IDENTIFIER_COLUMNS
    assert unexpected_secret_columns(ROOT) == []

    root = tmp_path / "tree"
    app = root / "app"
    app.mkdir(parents=True)
    versions = root / "alembic" / "versions"
    versions.mkdir(parents=True)
    (versions / "bad.py").write_text(
        'op.add_column("accounts", sa.Column("api_key", sa.String(64)))\n',
        encoding="utf-8",
    )
    (app / "bad.py").write_text(
        "\n".join(
            [
                "class Account(Base):",
                '    __tablename__ = "accounts"',
                "    password: Mapped[str] = mapped_column(String(128))",
                "    key: Mapped[str] = mapped_column(Text)",
                "    session_cookie: Mapped[str] = mapped_column(Text)",
                "    bearer: Mapped[str] = mapped_column(Text)",
                "    oauth_token: Mapped[str] = mapped_column(Text)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    assert unexpected_secret_columns(root) == [
        "accounts.api_key",
        "accounts.bearer",
        "accounts.key",
        "accounts.oauth_token",
        "accounts.password",
        "accounts.session_cookie",
    ]


def test_live_schema_scan_refuses_non_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DECK_TEST_DATABASE_URL",
        "postgresql+psycopg://postgres@127.0.0.1:1/controldeck",
    )
    with pytest.raises(DatabaseConfigurationError, match="_test"):
        get_test_database_url()
    with pytest.raises(DatabaseConfigurationError, match="_test"):
        secretish_columns_in_database("postgresql+psycopg://postgres@127.0.0.1:1/controldeck")


def test_migrated_test_database_holds_no_credential_columns() -> None:
    if not os.environ.get("DECK_TEST_DATABASE_URL", "").strip():
        pytest.skip("DECK_TEST_DATABASE_URL is not set (migrated schema column scan skipped)")
    url = _upgrade_test_database()
    assert secretish_columns_in_database(url) == HASH_COLUMNS | IDENTIFIER_COLUMNS


def test_settings_write_accepts_only_bool_or_int() -> None:
    """``update_settings`` rejects str, bytes and dict before it touches the session.

    ``paused``, ``stop_requested`` and lane pauses accept only ``bool``.
    ``max_parallel`` accepts only ``int`` in 1..16. The JSONB column itself has
    no database type check; this is the write path in ``app/db/settings.py``.
    """

    class _SessionNotUsed:
        def __getattr__(self, name: str) -> object:
            raise AssertionError(f"settings write reached the session via {name}")

    session = _SessionNotUsed()
    rejected = ("not-a-secret", b"not-a-secret", {"token": "x"})
    for value in rejected:
        with pytest.raises(RunnerSettingsError):
            update_settings(session, {"paused": value})  # type: ignore[arg-type]
        with pytest.raises(RunnerSettingsError):
            update_settings(session, {"max_parallel": value})  # type: ignore[arg-type]
    with pytest.raises(RunnerSettingsError):
        update_settings(session, {"paused": 1})  # type: ignore[arg-type]
    with pytest.raises(RunnerSettingsError):
        update_settings(session, {"max_parallel": True})  # type: ignore[arg-type]
    with pytest.raises(AssertionError, match="reached the session"):
        update_settings(session, {"paused": True})  # type: ignore[arg-type]
    with pytest.raises(AssertionError, match="reached the session"):
        update_settings(session, {"max_parallel": 2})  # type: ignore[arg-type]


def test_app_does_not_read_home_or_ssh(tmp_path: Path) -> None:
    assert home_or_ssh_reads(ROOT) == []
    assert _HOME_PATH_ALLOWLIST == {}

    root = tmp_path / "tree"
    target = root / "app" / "bad_home.py"
    target.parent.mkdir(parents=True)
    target.write_text(
        "\n".join(
            [
                "def load_key():",
                "    root = Path.home()",
                "    other = os.path.expanduser('~')",
                "    return root / '.ssh/' / other",
                "",
            ]
        ),
        encoding="utf-8",
    )
    assert home_or_ssh_reads(root) == [
        "app/bad_home.py:load_key:expanduser",
        "app/bad_home.py:load_key:path_home",
        "app/bad_home.py:load_key:ssh_dir",
    ]


def test_app_does_not_read_cli_logins(tmp_path: Path) -> None:
    assert cli_login_reads(ROOT) == []

    root = tmp_path / "tree"
    target = root / "app" / "bad_login.py"
    target.parent.mkdir(parents=True)
    target.write_text("path = Path.home() / '.codex' / 'auth.json'\n", encoding="utf-8")
    assert cli_login_reads(root) == ["app/bad_login.py:1"]


def test_examples_use_placeholders_for_secrets(tmp_path: Path) -> None:
    assert example_secret_values(ROOT) == []

    root = tmp_path / "tree"
    root.mkdir()
    line = "".join(["DECK_", "SECRET_KEY", "=", "not-a-placeholder"])
    (root / ".env.example").write_text(line + "\n", encoding="utf-8")
    assert example_secret_values(root) == [".env.example:1:DECK_SECRET_KEY"]


def test_tracked_files_have_no_key_material(tmp_path: Path) -> None:
    assert key_pattern_hits(ROOT) == []

    root = tmp_path / "tree"
    leak = root / "notes" / "leak.txt"
    leak.parent.mkdir(parents=True)
    header = "-----BEGIN " + "PRIVATE KEY-----"
    token = "gh" + "p_" + ("FAKE" * 9)
    leak.write_text(header + "\n" + token + "\n", encoding="utf-8")
    hits = key_pattern_hits(root)
    assert any(
        item.startswith("notes/leak.txt:") and item.endswith(":private_key") for item in hits
    )
    assert any(item.endswith(":github_token") for item in hits)


def test_gitignore_ignores_postgres_data_and_dumps(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / ".gitignore").write_text(
        (ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8"
    )
    bodies = {
        "pgdata/PG_VERSION": "17\n",
        "x.dump": "FAKE dump\n",
        "backup.sql.gz": "FAKE\n",
        "pgtest/PG_VERSION": "17\n",
        "cluster/PG_VERSION": "17\n",
        "cluster/postmaster.pid": "1\n",
        "cluster/pg_wal/00000001": "x\n",
        "docs/notes.sql": "-- source\n",
        "docs/pg_wal_note.md": "not a data directory\n",
    }
    for rel, body in bodies.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    ignored = (
        "pgdata/PG_VERSION",
        "x.dump",
        "backup.sql.gz",
        "pgtest/PG_VERSION",
        "cluster/PG_VERSION",
        "cluster/postmaster.pid",
        "cluster/pg_wal/00000001",
    )
    for rel in ignored:
        result = _git(repo, "check-ignore", "-q", rel, check=False)
        assert result.returncode == 0, rel
    for rel in ("docs/notes.sql", "docs/pg_wal_note.md"):
        result = _git(repo, "check-ignore", "-q", rel, check=False)
        assert result.returncode == 1, rel


def test_tracked_files_have_no_postgres_markers() -> None:
    tracked = _tracked(ROOT)
    assert [name for name in tracked if _PG_TRACKED.search(name)] == []
    # plugin-build/ is ignored and force-tracked. That pre-existing set is the
    # only cached ignored paths; the Postgres patterns must not add one.
    ignored = _git(ROOT, "ls-files", "-ci", "--exclude-standard")
    cached = [line for line in ignored.stdout.splitlines() if line]
    assert [name for name in cached if _PG_TRACKED.search(name)] == []
    assert all(name.startswith("plugin-build/") for name in cached)
