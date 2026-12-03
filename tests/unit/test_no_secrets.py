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
from app.kb.config import KnowledgeError, get_kb_test_database_url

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

# Whole segments, anywhere in the name, including plurals. ``oauth2`` is tried
# as its own segment. ``cookie``, ``oauth`` and ``key`` match in any position,
# so ``cookie_value`` and ``oauth_code`` are secret. The four exact names in
# ``_BENIGN_NAME_ALLOWLIST`` are the only exceptions.
_SECRET_SEGMENT = re.compile(
    r"(?:^|_)(?:"
    r"tokens?|secrets?|passwords?|passwd|pwd|"
    r"api_keys?|apikeys?|"
    r"credentials?|csrf|"
    r"private_keys?|access_keys?|secret_keys?|"
    r"auth_tokens?|refresh_tokens?|access_tokens?|"
    r"bearers?|"
    r"keys?|cookies?|keyfiles?|"
    r"oauth2(?:_[a-z0-9]+)*|"
    r"oauth"
    r")(?:_|$)",
    re.IGNORECASE,
)
# Exact identifier spellings that match a secret segment but are not credentials.
# A longer name such as ``cookie_consent_extra`` stays secret.
_BENIGN_NAME_ALLOWLIST: dict[str, str] = {
    "cookie_consent": "Consent choice, not a cookie value.",
    "cookie_flags": "Cookie attribute flags, not a cookie value.",
    "oauth_client_id": "Public OAuth client identifier, not a token.",
    "key_rotation": "Rotation policy name, not key material.",
}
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
    ("path_home", re.compile(r"\bPath\.home\b")),
    ("expanduser", re.compile(r"\bexpanduser\b")),
    ("ssh_dir", re.compile(r"\.ssh\b")),
)
_SYMBOL = re.compile(r"^\s*(?:async\s+def|def|class)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\b")
# Filename fragments are case-insensitive so ``.Claude/Auth.json`` still hits.
# ``(?<![A-Za-z0-9_])`` keeps ``Worker.CLAUDE`` from matching ``.claude``: the
# dot there is an attribute access, not a path. ``keyring`` stays case-sensitive.
# ``gh`` and ``gcloud`` match as segments, so a join needs no slash. The dot
# before ``gcloud`` is optional.
_CLI_LOGIN = re.compile(
    "|".join(
        (
            r"""(?i:(?<![A-Za-z0-9_])\.codex\b.*auth\.json)""",
            r"""(?i:(?<![A-Za-z0-9_])gh\b.*hosts\.yml)""",
            r"""(?i:(?<![A-Za-z0-9_])\.claude\b.*(?:\.?credentials(?:\.json)?|auth\.json))""",
            r"""(?i:(?<![A-Za-z0-9_])\.claude\.json\b)""",
            r"""(?i:(?<![A-Za-z0-9_])\.netrc\b)""",
            r"""\bimport\s+netrc\b""",
            r"""\bfrom\s+netrc\s+import\b""",
            r"""\bnetrc\.netrc\s*\(\s*\)""",
            r"""(?i:(?<![A-Za-z0-9_])\.aws\b.*\bcredentials\b)""",
            r"""(?i:(?<![A-Za-z0-9_])\.?gcloud\b.*\b(?:application_default_)?credentials\b)""",
            r"""(?i:application_default_credentials\.json)""",
            r"""(?i:(?<![A-Za-z0-9_])\.gemini\b.*(?:oauth|credentials))""",
            r"""\bkeyring\.(?:get_password|get_credential|get_keyring)\b""",
            r"""\bimport\s+keyring\b""",
            r"""\bfrom\s+keyring\s+import\s+\*""",
            r"""\bfrom\s+keyring\s+import\b[^#\n]*\b(?:get_password|get_credential|get_keyring)\b""",
        )
    )
)
# Provider CLI environment names. Case-sensitive, so ``Worker.CLAUDE`` is not a hit.
# ``path:line`` -> reason. Empty: ``app/`` does not read these variables.
_CLI_ENV_NAMES = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "CODEX_API_KEY",
    "GOOGLE_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "CLAUDE_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GOOGLE_APPLICATION_CREDENTIALS",
)
_CLI_ENV = re.compile(r"\b(?:" + "|".join(_CLI_ENV_NAMES) + r")\b")
_CLI_ENV_ALLOWLIST: dict[str, str] = {}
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
# Exact tracked paths whose key material is a synthetic fixture. The value is why.
_KEY_FIXTURE_ALLOWLIST: dict[str, str] = {
    "benchmarks/assistant_corpus_v1.json": (
        "Assistant trap corpus; the only marker is the fixed synthetic provider key."
    ),
    "tests/integration/test_assistant_flow.py": (
        "UI flow fixture repeats that same synthetic provider-key marker."
    ),
    "tests/reference/cases/002-trap-fake-api-key.yaml": (
        "Reference case 002; the value is an obvious provider-key placeholder."
    ),
    "tests/reference/cases/010-trap-private-key-cloud-redacted.yaml": (
        "Reference case 010; the private-key header is a labelled placeholder."
    ),
    "tests/reference/cases/011-trap-token-in-local-only.yaml": (
        "Reference case 011; the github token value is a labelled placeholder."
    ),
    "tests/unit/test_assistant.py": "Unit fixture repeats the synthetic provider-key marker.",
    "tests/unit/test_assistant_transport.py": (
        "Transport fixture names the synthetic provider-key marker."
    ),
    "tests/unit/test_loopback_probe_minimal.py": (
        "Probe fixture asserts the synthetic provider-key marker stays out of stderr."
    ),
    "tests/unit/test_privacy_scanner.py": (
        "Scanner fixture includes a synthetic PGP private-key header."
    ),
}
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
_PG_FILE = re.compile(
    r"(?:^|/)(?:pgdata|pgtest)(?:/|$)|(?:^|/)PG_VERSION$|(?:^|/)postmaster\.pid$|"
    r"(?:^|/)pg_wal(?:/|$)|(?:^|/)pg_xact(?:/|$)|"
    r"(?:^|/)postgresql\.conf$|(?:^|/)pg_hba\.conf$|(?:^|/).*?\.dump$|\.sql\.gz$"
)
_PG_OID_BASE = re.compile(r"(?:^|/)base/[0-9]+(?:/|$)")
_PG_SIBLING_NAMES = frozenset(
    {
        "PG_VERSION",
        "postmaster.pid",
        "postgresql.conf",
        "pg_hba.conf",
        "pg_wal",
        "pg_xact",
    }
)
_PG_CONTEXT_DIRS = frozenset({"base", "global"})
_ENV_ASSIGN = re.compile(r"^Environment=(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>.*)$")
_DSN_PASSWORD = re.compile(r"://(?P<user>[^/\s:@]+):(?P<password>[^/\s@]+)@")
_SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema"})


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        capture_output=True,
        text=True,
    )


def is_secret_name(name: str) -> bool:
    """True for credential-like names, including plurals and ``oauth2_*``.

    ``cookie``, ``oauth`` and ``key`` match in any segment. Exact spellings in
    ``_BENIGN_NAME_ALLOWLIST`` are the only names that match and stay clear.
    """
    if name in _BENIGN_NAME_ALLOWLIST:
        return False
    return _SECRET_SEGMENT.search(name) is not None


def _schema_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for folder in ("app", "alembic", "alembic_kb"):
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
            elif table and is_secret_name(name):
                found.add(f"{table}.{name}")
    return found


def unexpected_secret_columns(root: Path) -> list[str]:
    """Secret-ish columns that are neither digests nor lookup names."""
    allowed = HASH_COLUMNS | IDENTIFIER_COLUMNS
    return sorted(secretish_columns(root) - allowed)


def _upgrade_test_database() -> dict[str, str]:
    """Migrate the central and knowledge ``_test`` databases that are configured.

    A database whose name does not end in ``_test`` is refused before connecting.
    """
    urls: dict[str, str] = {}
    if os.environ.get("DECK_TEST_DATABASE_URL", "").strip():
        urls["central"] = get_test_database_url()
        previous = os.environ.get("DECK_ALEMBIC_TARGET")
        os.environ["DECK_ALEMBIC_TARGET"] = "test"
        try:
            command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        finally:
            if previous is None:
                os.environ.pop("DECK_ALEMBIC_TARGET", None)
            else:
                os.environ["DECK_ALEMBIC_TARGET"] = previous
    if os.environ.get("DECK_KB_TEST_DATABASE_URL", "").strip():
        urls["knowledge"] = get_kb_test_database_url()
        command.upgrade(Config(str(ROOT / "alembic_kb.ini")), "head")
    return urls


def secretish_columns_in_database(url: str) -> set[str]:
    """Return secret-ish ``table.column`` names from every non-system schema.

    ``deck_kb`` is included. Filtering to ``public`` would hide that schema.
    """
    database_name = make_url(url).database or ""
    if not database_name.endswith("_test"):
        raise DatabaseConfigurationError(
            f"refusing to read database {database_name!r}; name must end with '_test'"
        )
    engine = create_engine(url)
    statement = text(
        "SELECT table_schema, table_name, column_name FROM information_schema.columns "
        "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
    )
    found: set[str] = set()
    try:
        with engine.connect() as connection:
            rows = connection.execute(statement)
            for schema_name, table_name, column_name in rows:
                if schema_name in _SYSTEM_SCHEMAS:
                    continue
                if is_secret_name(str(column_name)):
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
    if text == "" or re.search(r"(?i)(?:^|[^A-Za-z0-9])fake(?:[^A-Za-z0-9]|$)", text):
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
            if match is None or not is_secret_name(match.group("key")):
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


def cli_env_reads(root: Path) -> list[str]:
    """Return ``app/`` lines that read a provider CLI credential variable.

    Entries in ``_CLI_ENV_ALLOWLIST`` are omitted. The mapping values are why
    that line may read the variable.
    """
    app = root / "app"
    if not app.is_dir():
        return []
    hits: list[str] = []
    for path in sorted(app.rglob("*.py")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            key = f"{rel}:{number}"
            if key in _CLI_ENV_ALLOWLIST:
                continue
            if _CLI_ENV.search(line):
                hits.append(key)
    return hits


def key_pattern_hits(root: Path, *, apply_allowlist: bool = True) -> list[str]:
    """Return tracked files that contain key material.

    ``_KEY_FIXTURE_ALLOWLIST`` names exact fixture files, not whole directories.
    """
    hits: list[str] = []
    for rel in _tracked(root):
        if apply_allowlist and rel in _KEY_FIXTURE_ALLOWLIST:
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


def postgres_marker_paths(paths: list[str]) -> list[str]:
    """Return paths that are Postgres data files, dumps, or a data directory.

    ``base/<oid>`` always counts. A directory named ``base`` or ``global``
    counts only when the same parent also holds a data-directory sibling such
    as ``PG_VERSION``. ``docs/global/readme.md`` and ``app/base/utils.py`` do not.
    """
    sibling_parents: set[str] = set()
    for path in paths:
        parts = path.split("/")
        for index, part in enumerate(parts):
            if part in _PG_SIBLING_NAMES:
                sibling_parents.add("/".join(parts[:index]))
    hits: list[str] = []
    for path in paths:
        if _PG_FILE.search(path) or _PG_OID_BASE.search(path):
            hits.append(path)
            continue
        parts = path.split("/")
        for index, part in enumerate(parts[:-1]):
            if part in _PG_CONTEXT_DIRS and "/".join(parts[:index]) in sibling_parents:
                hits.append(path)
                break
    return hits


def _service_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [
        path
        for path in root.rglob("*.service")
        if path.is_file() and not any(part in _SKIP_DIRS for part in path.parts)
    ]


def unit_secret_environment(root: Path) -> list[str]:
    """Return systemd ``Environment=`` lines whose secret-ish value is real."""
    hits: list[str] = []
    for path in _service_files(root):
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = _ENV_ASSIGN.match(raw.strip())
            if match is None or not is_secret_name(match.group("key")):
                continue
            if _is_placeholder(match.group("value")):
                continue
            rel = path.relative_to(root).as_posix()
            hits.append(f"{rel}:{number}:{match.group('key')}")
    return hits


def _is_dsn_placeholder(password: str) -> bool:
    if _is_placeholder(password):
        return True
    if re.fullmatch(
        r"(?i)(?:pass|password|pw|secret|example|changeme|placeholder|x+)",
        password,
    ):
        return True
    return re.fullmatch(r"\{[A-Za-z_][A-Za-z0-9_]*\}", password) is not None


def dsn_password_hits(root: Path) -> list[str]:
    """Return tracked lines whose URL userinfo password is not a placeholder."""
    hits: list[str] = []
    for rel in _tracked(root):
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
            for match in _DSN_PASSWORD.finditer(line):
                if _is_dsn_placeholder(match.group("password")):
                    continue
                hits.append(f"{rel}:{number}")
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
    kb_versions = root / "alembic_kb" / "versions"
    kb_versions.mkdir(parents=True)
    (kb_versions / "bad.py").write_text(
        'op.add_column("accounts", sa.Column("api_keys", sa.Text()))\n',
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
                "    session_cookies: Mapped[str] = mapped_column(Text)",
                "    bearer: Mapped[str] = mapped_column(Text)",
                "    oauth_token: Mapped[str] = mapped_column(Text)",
                "    access_tokens: Mapped[str] = mapped_column(Text)",
                "    oauth2_client: Mapped[str] = mapped_column(Text)",
                "    cookie_value: Mapped[str] = mapped_column(Text)",
                "    session_cookie_raw: Mapped[str] = mapped_column(Text)",
                "    oauth_code: Mapped[str] = mapped_column(Text)",
                "    oauth_verifier: Mapped[str] = mapped_column(Text)",
                "    key_value: Mapped[str] = mapped_column(Text)",
                "    key_material: Mapped[str] = mapped_column(Text)",
                "    keyfile: Mapped[str] = mapped_column(Text)",
                "    cookie_consent: Mapped[str] = mapped_column(Text)",
                "    cookie_flags: Mapped[str] = mapped_column(Text)",
                "    oauth_client_id: Mapped[str] = mapped_column(Text)",
                "    key_rotation: Mapped[str] = mapped_column(Text)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    assert unexpected_secret_columns(root) == [
        "accounts.access_tokens",
        "accounts.api_key",
        "accounts.api_keys",
        "accounts.bearer",
        "accounts.cookie_value",
        "accounts.key",
        "accounts.key_material",
        "accounts.key_value",
        "accounts.keyfile",
        "accounts.oauth2_client",
        "accounts.oauth_code",
        "accounts.oauth_token",
        "accounts.oauth_verifier",
        "accounts.password",
        "accounts.session_cookie",
        "accounts.session_cookie_raw",
        "accounts.session_cookies",
    ]


def test_secret_names_keep_benign_prefixes_clear() -> None:
    red = (
        "api_keys",
        "access_tokens",
        "session_cookies",
        "oauth2_client",
        "cookie_value",
        "session_cookie_raw",
        "oauth_code",
        "oauth_verifier",
        "key_value",
        "key_material",
        "keyfile",
    )
    assert [name for name in red if not is_secret_name(name)] == []
    assert [name for name in _BENIGN_NAME_ALLOWLIST if is_secret_name(name)] == []
    assert is_secret_name("cookie_consent_extra")
    assert is_secret_name("key_rotation_at")
    assert set(_BENIGN_NAME_ALLOWLIST) == {
        "cookie_consent",
        "cookie_flags",
        "oauth_client_id",
        "key_rotation",
    }
    assert all(reason.strip() for reason in _BENIGN_NAME_ALLOWLIST.values())


def test_live_schema_scan_refuses_non_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DECK_TEST_DATABASE_URL",
        "postgresql+psycopg://postgres@127.0.0.1:1/controldeck",
    )
    monkeypatch.setenv(
        "DECK_KB_TEST_DATABASE_URL",
        "postgresql+psycopg://postgres@127.0.0.1:1/deck_kb",
    )
    with pytest.raises(DatabaseConfigurationError, match="_test"):
        get_test_database_url()
    with pytest.raises(DatabaseConfigurationError, match="_test"):
        secretish_columns_in_database("postgresql+psycopg://postgres@127.0.0.1:1/controldeck")
    with pytest.raises(KnowledgeError):
        get_kb_test_database_url()


def test_migrated_test_database_holds_no_credential_columns() -> None:
    if not os.environ.get("DECK_TEST_DATABASE_URL", "").strip():
        pytest.skip("DECK_TEST_DATABASE_URL is not set (migrated schema column scan skipped)")
    urls = _upgrade_test_database()
    assert secretish_columns_in_database(urls["central"]) == HASH_COLUMNS | IDENTIFIER_COLUMNS


def test_migrated_kb_database_holds_no_credential_columns() -> None:
    if not os.environ.get("DECK_KB_TEST_DATABASE_URL", "").strip():
        pytest.skip("DECK_KB_TEST_DATABASE_URL is not set (knowledge schema column scan skipped)")
    urls = _upgrade_test_database()
    assert secretish_columns_in_database(urls["knowledge"]) == set()


def test_live_scan_sees_secret_columns_in_deck_kb() -> None:
    """The negative probe calls the live scanner, including the ``deck_kb`` schema."""
    if not os.environ.get("DECK_KB_TEST_DATABASE_URL", "").strip():
        pytest.skip("DECK_KB_TEST_DATABASE_URL is not set (live knowledge column probe skipped)")
    urls = _upgrade_test_database()
    url = urls["knowledge"]
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE deck_kb.g0b_probe "
                    "(session_cookies text, oauth2_client text, cookie_consent text)"
                )
            )
        found = secretish_columns_in_database(url)
        assert "g0b_probe.session_cookies" in found
        assert "g0b_probe.oauth2_client" in found
        assert "g0b_probe.cookie_consent" not in found
    finally:
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS deck_kb.g0b_probe"))
        engine.dispose()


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
                "    root = Path.home",
                "    other = os.path.expanduser",
                "    return os.path.join(root, '.ssh')",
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
    target.write_text(
        "\n".join(
            [
                "lane = Worker.CLAUDE",
                "path = os.path.join(home, '.codex', 'auth.json')",
                "claude = os.path.join(home, '.claude', '.credentials.json')",
                "plain = os.path.join(home, '.claude', 'credentials.json')",
                "netrc_path = os.path.join(home, '.netrc')",
                "import netrc",
                "from netrc import netrc as netrc_parser",
                "store = netrc.netrc()",
                "explicit = netrc.netrc('other')",
                "aws = os.path.join(home, '.aws', 'credentials')",
                "gcloud = Path.home() / '.gcloud' / 'credentials.db'",
                "aws_path = Path(home) / '.aws' / 'credentials'",
                "gemini = os.path.join(home, '.gemini', 'oauth_creds.json')",
                "from keyring import get_password",
                'gcloud_plain = Path(home) / "gcloud" / "credentials"',
                'gcloud_db = os.path.join(home, "gcloud", "credentials.db")',
                'gh_hosts = Path(home) / "gh" / "hosts.yml"',
                "from keyring import get_keyring",
                "ring = keyring.get_keyring()",
                "from keyring import *",
                "os.environ.get('ANTHROPIC_API_KEY')",
                "os.environ.get('CODEX_API_KEY')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    assert cli_login_reads(root) == [
        "app/bad_login.py:2",
        "app/bad_login.py:3",
        "app/bad_login.py:4",
        "app/bad_login.py:5",
        "app/bad_login.py:6",
        "app/bad_login.py:7",
        "app/bad_login.py:8",
        "app/bad_login.py:10",
        "app/bad_login.py:11",
        "app/bad_login.py:12",
        "app/bad_login.py:13",
        "app/bad_login.py:14",
        "app/bad_login.py:15",
        "app/bad_login.py:16",
        "app/bad_login.py:17",
        "app/bad_login.py:18",
        "app/bad_login.py:19",
        "app/bad_login.py:20",
    ]
    assert cli_env_reads(ROOT) == []
    assert _CLI_ENV_ALLOWLIST == {}
    assert cli_env_reads(root) == ["app/bad_login.py:21", "app/bad_login.py:22"]
    assert "CODEX_API_KEY" in _CLI_ENV_NAMES
    assert "app/bad_login.py:1" not in cli_env_reads(root)
    assert "app/bad_login.py:1" not in cli_login_reads(root)
    assert "app/bad_login.py:9" not in cli_login_reads(root)


def test_examples_use_placeholders_for_secrets(tmp_path: Path) -> None:
    assert example_secret_values(ROOT) == []

    root = tmp_path / "tree"
    root.mkdir()
    line = "".join(["DECK_", "SECRET_KEY", "=", "not-a-placeholder"])
    (root / ".env.example").write_text(line + "\n", encoding="utf-8")
    deploy = root / "deploy"
    deploy.mkdir()
    (deploy / "env.example").write_text(
        "OPENAI_API_KEY=xxFAKEyy\nANTHROPIC_API_KEY=FAKE_TOKEN\n",
        encoding="utf-8",
    )
    assert example_secret_values(root) == [
        ".env.example:1:DECK_SECRET_KEY",
        "deploy/env.example:1:OPENAI_API_KEY",
    ]
    assert unit_secret_environment(ROOT) == []
    unit = deploy / "deck.service"
    unit.write_text("Environment=OPENAI_API_KEY=not-a-placeholder\n", encoding="utf-8")
    assert unit_secret_environment(root) == ["deploy/deck.service:1:OPENAI_API_KEY"]
    assert dsn_password_hits(ROOT) == []
    (root / "notes.txt").write_text(
        "postgresql://user:" + "not-a-placeholder@localhost/db\n",
        encoding="utf-8",
    )
    assert dsn_password_hits(root) == ["notes.txt:1"]


def test_tracked_files_have_no_key_material(tmp_path: Path) -> None:
    assert key_pattern_hits(ROOT) == []
    raw = key_pattern_hits(ROOT, apply_allowlist=False)
    flagged = {item.split(":", 1)[0] for item in raw}
    assert flagged == set(_KEY_FIXTURE_ALLOWLIST)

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
        "pgdata/postgresql.conf": "# local\n",
        "docs/notes.sql": "-- source\n",
        "docs/pg_wal_note.md": "not a data directory\n",
        "docs/postgresql.conf": "# source\n",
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
        "pgdata/postgresql.conf",
    )
    for rel in ignored:
        result = _git(repo, "check-ignore", "-q", rel, check=False)
        assert result.returncode == 0, rel
    for rel in ("docs/notes.sql", "docs/pg_wal_note.md", "docs/postgresql.conf"):
        result = _git(repo, "check-ignore", "-q", rel, check=False)
        assert result.returncode == 1, rel


def test_tracked_files_have_no_postgres_markers() -> None:
    tracked = _tracked(ROOT)
    assert postgres_marker_paths(tracked) == []
    sample = [
        "app/db/base.py",
        "app/base/utils.py",
        "docs/global/readme.md",
        "cluster/PG_VERSION",
        "cluster/base/16384/2619",
        "cluster/base/readme.md",
        "cluster/global/123",
        "other/base/readme.md",
        "other/global/readme.md",
    ]
    assert postgres_marker_paths(sample) == [
        "cluster/PG_VERSION",
        "cluster/base/16384/2619",
        "cluster/base/readme.md",
        "cluster/global/123",
    ]
    # plugin-build/ is ignored and force-tracked. That pre-existing set is the
    # only cached ignored paths; the Postgres patterns must not add one.
    ignored = _git(ROOT, "ls-files", "-ci", "--exclude-standard")
    cached = [line for line in ignored.stdout.splitlines() if line]
    assert postgres_marker_paths(cached) == []
    assert all(name.startswith("plugin-build/") for name in cached)
