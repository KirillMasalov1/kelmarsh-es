PYTHON ?= python3
PROFILE ?= base
PY = .venv/bin/python
CLI = $(PY) -m database.importer.main
.PHONY: setup env db-up db-down db-reset download migrate import validate test

setup: db-up
	$(MAKE) migrate
	$(MAKE) download
	$(MAKE) import
	$(MAKE) validate

.venv/ready: requirements.txt
	$(PYTHON) -m venv .venv
	$(PY) -m pip install -r requirements.txt
	touch $@

env: .venv/ready
	$(CLI) env

db-up: env
	docker compose up -d --wait db

db-down:
	docker compose down

db-reset:
	@test "$(CONFIRM)" = DELETE || (echo 'Удаление локальной БД требует CONFIRM=DELETE'; exit 1)
	docker compose down -v
	$(MAKE) setup

download migrate import validate: env
	$(CLI) $@ --profile $(PROFILE)

test: .venv/ready check-contracts
	$(PY) -m unittest discover -s tests -v

.PHONY: test-db
test-db: db-up
	PYTHONPATH=. $(PY) tests/postgres_check.py

.PHONY: contracts check-contracts
contracts:
	$(PYTHON) -m tools.contracts

check-contracts:
	$(PYTHON) -m tools.contracts --check

.PHONY: test-e2e run
test-e2e: db-up
	$(PY) -m unittest discover -s tests/e2e -v

run: db-up
	$(PY) -m uvicorn backend.main:create_app --factory --workers 1
