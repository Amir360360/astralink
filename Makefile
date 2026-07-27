# ==============================================================================
# AstraSocial — developer commands
#
#   make up          full stack in Docker
#   make dev         backend locally against Dockerised data services
#   make check       everything CI runs, locally
# ==============================================================================

.DEFAULT_GOAL := help
SHELL := /bin/bash
BACKEND := backend
FRONTEND := frontend
VENV := $(BACKEND)/.venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
COMPOSE := docker compose

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

# ---------------------------------------------------------------- docker
.PHONY: up
up: ## Build and start everything (migrations and seed run automatically)
	@test -f .env || (cp .env.example .env && echo "→ created .env from .env.example")
	$(COMPOSE) up --build

.PHONY: up-d
up-d: ## Same, detached
	@test -f .env || cp .env.example .env
	$(COMPOSE) up --build -d
	@echo ""
	@echo "  frontend    http://localhost:3000"
	@echo "  API docs    http://localhost:8000/docs"
	@echo "  legacy UI   http://localhost:8080"
	@echo "  MinIO       http://localhost:9001"
	@echo ""
	@echo "  sign in as 'nadia' with password 'astra-demo-passphrase'"

.PHONY: down
down: ## Stop everything, keep the volumes
	$(COMPOSE) down

.PHONY: nuke
nuke: ## Stop everything and delete the volumes (destroys all data)
	$(COMPOSE) down -v --remove-orphans

.PHONY: logs
logs: ## Tail application logs
	$(COMPOSE) logs -f api worker worker-media beat

.PHONY: ps
ps: ## Service status
	$(COMPOSE) ps

# ---------------------------------------------------------------- local dev
.PHONY: install
install: ## Create the virtualenv and install backend + frontend dependencies
	python3 -m venv $(VENV)
	$(PIP) install --upgrade pip setuptools wheel
	cd $(BACKEND) && ../$(VENV)/bin/pip install -e ".[dev,observability]"
	cd $(FRONTEND) && npm install

.PHONY: services
services: ## Start only the data services (Postgres, Redis, MinIO, Meilisearch)
	$(COMPOSE) up -d db redis minio minio-init meilisearch

.PHONY: dev
dev: ## Run the API locally with reload (needs `make services`)
	cd $(BACKEND) && ../$(VENV)/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

.PHONY: dev-frontend
dev-frontend: ## Run the Next.js dev server
	cd $(FRONTEND) && npm run dev

.PHONY: dev-legacy
dev-legacy: ## Run the zero-build fallback UI
	$(VENV)/bin/uvicorn legacy_ui.app:app --reload --port 8080

.PHONY: worker
worker: ## Run a Celery worker locally
	cd $(BACKEND) && ../$(VENV)/bin/celery -A app.workers.celery_app.celery_app worker --loglevel=info

.PHONY: beat
beat: ## Run the Celery scheduler locally
	cd $(BACKEND) && ../$(VENV)/bin/celery -A app.workers.celery_app.celery_app beat --loglevel=info

# ---------------------------------------------------------------- database
.PHONY: migrate
migrate: ## Apply migrations
	cd $(BACKEND) && ../$(VENV)/bin/alembic upgrade head

.PHONY: migration
migration: ## Autogenerate a migration:  make migration m="add widgets"
	cd $(BACKEND) && ../$(VENV)/bin/alembic revision --autogenerate -m "$(m)"

.PHONY: downgrade
downgrade: ## Roll back one migration
	cd $(BACKEND) && ../$(VENV)/bin/alembic downgrade -1

.PHONY: seed
seed: ## Load demo data (20 users, 60 posts, chats, stories)
	cd $(BACKEND) && PYTHONPATH=. ../$(VENV)/bin/python -m app.db.seed

.PHONY: reindex
reindex: ## Rebuild the search index from PostgreSQL
	cd $(BACKEND) && PYTHONPATH=. ../$(VENV)/bin/python -c \
	  "from app.workers.tasks import reindex_everything; print(reindex_everything())"

.PHONY: reset-db
reset-db: ## Drop, recreate, migrate and seed (destructive)
	$(COMPOSE) exec -T db psql -U astra -d postgres -c "DROP DATABASE IF EXISTS astrasocial;"
	$(COMPOSE) exec -T db psql -U astra -d postgres -c "CREATE DATABASE astrasocial OWNER astra;"
	$(MAKE) migrate seed

# ---------------------------------------------------------------- quality
.PHONY: check
check: lint typecheck test ## Everything CI runs

.PHONY: lint
lint: ## ruff + black + eslint
	cd $(BACKEND) && ../$(VENV)/bin/ruff check app tests scripts
	cd $(BACKEND) && ../$(VENV)/bin/black --check app tests scripts
	cd $(FRONTEND) && npm run lint

.PHONY: format
format: ## Fix what can be fixed automatically
	cd $(BACKEND) && ../$(VENV)/bin/ruff check --fix app tests scripts
	cd $(BACKEND) && ../$(VENV)/bin/black app tests scripts

.PHONY: typecheck
typecheck: ## mypy + tsc
	cd $(BACKEND) && ../$(VENV)/bin/mypy app
	cd $(FRONTEND) && npm run typecheck

.PHONY: test
test: ## Backend test suite (needs a running PostgreSQL)
	cd $(BACKEND) && PYTHONPATH=. ../$(VENV)/bin/pytest

.PHONY: test-cov
test-cov: ## Test suite with a coverage report
	cd $(BACKEND) && PYTHONPATH=. ../$(VENV)/bin/pytest --cov=app --cov-report=term-missing --cov-report=html

.PHONY: query-count
query-count: ## Prove the hot endpoints are N+1-free
	cd $(BACKEND) && PYTHONPATH=. ../$(VENV)/bin/python scripts/query_count.py

.PHONY: contrast
contrast: ## Check every palette pair against WCAG 2.2 AA
	node scripts/contrast_check.mjs

.PHONY: check-classes
check-classes: ## Catch Tailwind classes that generate no CSS (needs a built frontend)
	node scripts/check_tailwind_classes.mjs

.PHONY: loadtest
loadtest: ## k6 load test against a running API
	k6 run scripts/loadtest.js

.PHONY: security
security: ## Dependency vulnerability scan
	cd $(BACKEND) && ../$(VENV)/bin/pip install -q pip-audit && ../$(VENV)/bin/pip-audit || true
	cd $(FRONTEND) && npm audit --audit-level=high || true

# ---------------------------------------------------------------- ops
.PHONY: backup
backup: ## Dump the database to ./backups
	bash scripts/backup.sh

.PHONY: shell
shell: ## Python shell with the app and models loaded
	cd $(BACKEND) && PYTHONPATH=. ../$(VENV)/bin/python -i -c \
	  "import asyncio; from app.models import *; from app.db.session import session_scope; \
	   print('models + session_scope loaded')"

.PHONY: psql
psql: ## psql inside the database container
	$(COMPOSE) exec db psql -U astra -d astrasocial

.PHONY: redis-cli
redis-cli: ## redis-cli inside the Redis container
	$(COMPOSE) exec redis redis-cli

.PHONY: zip
zip: ## Build the distributable archive
	cd .. && zip -qr astrasocial.zip astrasocial/ \
	  -x "*/node_modules/*" "*/__pycache__/*" "*/.venv/*" "*/.next/*" "*/.git/*" \
	     "*/.pytest_cache/*" "*/.ruff_cache/*" "*/.mypy_cache/*" "*.pyc"
	@echo "→ ../astrasocial.zip"
