.PHONY: install stub-run test lint up down phoenix

install:
	pip install -e ".[dev]"

stub-run:
	TRACING_ENABLED=$${TRACING_ENABLED:-0} python -m guarded_dep_agent.main run --stub

test:
	pytest -q

lint:
	ruff check src tests

# Postgres only — Day 1. Sandbox + approval services arrive Week 2.
up:
	docker compose up -d postgres

down:
	docker compose down

# Phoenix, mirroring Project 1's manual-start pattern
phoenix:
	@docker rm -f phoenix >/dev/null 2>&1 || true
	docker run -d --name phoenix -p 6006:6006 -p 4317:4317 \
		-e PHOENIX_ENABLE_AUTH=false arizephoenix/phoenix:latest
	@echo "Phoenix UI: http://localhost:6006"

sandbox-image:
	docker build -t guarded-dep-agent-sandbox:0.1.0 sandbox/