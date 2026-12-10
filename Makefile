.PHONY: install up down db-reset sim demo eval lint fmt typecheck test test-integration check

install:            ## Install runtime and dev dependencies
	uv sync

up:                 ## Start PostgreSQL and apply sql/*.sql on first start
	docker compose up -d --wait

down:               ## Stop PostgreSQL (data volume is kept)
	docker compose down

db-reset:           ## Drop the data volume and re-create the schema
	docker compose down -v
	docker compose up -d --wait

SCENARIO ?= column_rename
SEED ?= 1
sim:                ## Run one scenario: make sim SCENARIO=unit_change SEED=2
	uv run dq-rca sim run $(SCENARIO) --seed $(SEED)

demo:               ## Keyless demo from recorded responses: make demo SCENARIO=unit_change
	uv run dq-rca demo $(SCENARIO) --seed $(SEED)

BUDGET ?= 3.0
eval:               ## Ground-truth eval on the live model (needs ANTHROPIC_API_KEY); resumable
	uv run dq-rca eval --budget $(BUDGET)

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy

test:               ## Unit and graph tests: no database, no LLM
	uv run pytest -m "not integration"

test-integration:   ## Tests against PostgreSQL (requires `make up`)
	uv run pytest -m integration

check: lint typecheck test
