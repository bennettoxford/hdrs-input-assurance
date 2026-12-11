set positional-arguments := true

# List available commands
default:
    @"{{ just_executable() }}" --list

# Install dev requirements into venv, exactly as locked
devenv:
    uv sync --locked

# *args is variadic, 0 or more. This allows us to do `just test -k match`, for example.

# Run the tests
test *args:
    uv run --locked pytest "$@"

# Classify job-server producing jobs. Requires DATABASE_URL (see README.md)
classify:
    uv run --locked python scripts/classify_jobs.py

# Build the HTML report from the classified jobs and airlock CSV exports
build *args:
    uv run --locked python scripts/build_report.py "$@"

# Classify jobs, then build the report
run: classify build

format *args:
    uv run --locked ruff format --diff --quiet "$@"

lint *args:
    uv run --locked ruff check "$@" .

# Run the various dev checks but does not change any files
check:
    #!/usr/bin/env bash
    set -euo pipefail

    failed=0

    check() {
      echo -e "\e[1m=> ${1}\e[0m"
      rc=0
      eval $1 || rc=$?
      if [[ $rc != 0 ]]; then
        failed=$((failed + 1))
        echo -e "\n"
      fi
    }

    check "just format"
    check "just lint"

    if [[ $failed > 0 ]]; then
      echo -en "\e[1;31m"
      echo "   $failed checks failed"
      echo -e "\e[0m"
      exit 1
    fi

# Fix formatting and import sort ordering
fix:
    -uv run --locked ruff check --fix .
    -uv run --locked ruff format .
