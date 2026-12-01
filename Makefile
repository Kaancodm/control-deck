.PHONY: lint test test-server validate reference canary loadtest set-password unlock-login install start stop status update backup retention restore-probe gate

# First commit excluded from the gitleaks range. Pull requests pass the base SHA.
BASE ?= origin/main

set-password:
	uv run python scripts/set_password.py

unlock-login:
	uv run python scripts/unlock_login.py --target configured --confirm-unlock

lint:
	uv run ruff check --no-cache .
	uv run ruff format --check .
	uv run mypy app/
	uv run python scripts/check_rules.py

test:
	uv run pytest

reference:
	uv run python scripts/run_reference.py

canary:
	uv run python scripts/live_canary.py $(ARGS)

loadtest:
	uv run python scripts/loadtest.py $(ARGS)

# Sequential local test-DB gate; no real provider or server acceptance run.
test-server:
	uv run python scripts/loadtest.py --test-server $(ARGS)

validate:
	uv run python scripts/validate.py task tests/unit/examples/task_valid_01.json
	uv run python scripts/validate.py result tests/unit/examples/result_valid_01.json

install start stop status update:
	uv run python -m app.operations.service $@ $(ARGS)

backup retention restore-probe:
	uv run python -m app.operations.main $@ $(ARGS)

# Tree check, then gitleaks on commits after BASE. A missing binary fails the gate.
gate:
	uv run python scripts/check_rules.py
	@command -v gitleaks >/dev/null 2>&1 || { \
		printf '%s\n' "error: gitleaks is not installed. Install the official gitleaks release and retry. The gate does not pass without it." >&2; \
		exit 1; \
	}
	@git rev-parse --verify "$(BASE)^{commit}" >/dev/null 2>&1 || { \
		printf '%s\n' "error: BASE commit '$(BASE)' is not available. Fetch it and retry." >&2; \
		exit 1; \
	}
	gitleaks git --log-opts="$(BASE)..HEAD" --config .gitleaks.toml --redact
