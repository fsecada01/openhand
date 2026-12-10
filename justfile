default:
    @just --list

# --- Dev ---

install:
    uv sync --group dev

dev:
    uv run uvicorn app.main:app --reload

dev-port port:
    uv run uvicorn app.main:app --reload --port {{port}}

# --- Quality ---

lint:
    uv run ruff check . && uv run ruff format --check .

fmt:
    uv run ruff check --fix . && uv run ruff format .

test:
    uv run pytest

test-one path:
    uv run pytest {{path}}

check: lint test

# --- Docker ---

docker-build:
    docker compose build

docker-up:
    docker compose up --build -d

docker-down:
    docker compose down

docker-restart: docker-down docker-up

docker-logs:
    docker compose logs -f

docker-ps:
    docker compose ps

docker-shell:
    docker compose exec openhand /bin/bash

# Drops the named volume too — local sqlite data is gone after this.
docker-clean:
    docker compose down -v

# --- Claude Code ---

claude:
    claude

claude-p prompt:
    claude -p "{{prompt}}" --output-format json

# --- Misc ---

# Old `screening` rows (before ticket #7) hold full profiles. Reports
# how many; pass --apply to turn them into summaries and drop the table.
# In production: docker compose exec openhand python -m app.legacy_screenings
legacy-screenings *args:
    uv run python -m app.legacy_screenings {{args}}

# Wipes the local dev sqlite file (not the Docker volume).
db-reset:
    rm -f openhand.db
