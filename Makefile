GEMFURY_PUSH_TOKEN ?= DEFAULT_TOKEN
POETRY_PYPI_TOKEN ?= DEFAULT_TOKEN

OPENWIKI_VERSION ?= 0.5.1
OPENWIKI := npx --yes openwiki@$(OPENWIKI_VERSION)

OPENWIKI_PROVIDER          ?= openai-compatible
OPENWIKI_MODEL_ID          ?= deepseek-v4-flash-vision-exp
OPENAI_COMPATIBLE_BASE_URL ?= https://api.deepseek.com/v1

OPENWIKI_TELEMETRY_DISABLED ?= 1
export OPENWIKI_PROVIDER OPENWIKI_MODEL_ID OPENAI_COMPATIBLE_BASE_URL
export OPENWIKI_TELEMETRY_DISABLED
export OPENAI_COMPATIBLE_API_KEY

COVERAGE_MIN ?= 85
COVERAGE_ARGS = --cov --cov-fail-under=$(COVERAGE_MIN) --cov-report=term-missing --cov-report=xml

.SILENT: configure-gemfury

add-gemfury-repo:
	poetry config repositories.fury https://pypi.fury.io/sincpro/

configure-gemfury: add-gemfury-repo
	poetry config http-basic.fury $(GEMFURY_PUSH_TOKEN) NOPASS

prepare-environment:
	echo "Using pipx, if not installed, please install it first: https://pypa.github.io/pipx/installation/"
	pipx install poetry
	pipx install black
	pipx install autoflake
	pipx install isort
	pipx install pyright
	pipx install pre-commit
	pipx ensurepath
	pre-commit install

install: add-gemfury-repo
	poetry install

# What is checked. `unit` is Python alone, and the CI runs it on every push. The other three run when
# somebody asks for them, here or in the workflow *Integration tests*: `integration`, `load` and `desktop`.
# Which test is of which one is in `tests/categories.py`.
CHECKS ?= unit

ifeq ($(CHECKS),desktop)
init: prepare-desktop-environment install
else
init: prepare-environment install
endif

ipython:
	poetry run ipython

check-openwiki:
	@command -v npx >/dev/null 2>&1 || { \
	  echo >&2 "✘ npx not found. Install Node >= 22."; exit 1; }
	@node -e 'process.exit(parseInt(process.versions.node, 10) >= 22 ? 0 : 1)' || { \
	  echo >&2 "✘ Node >= 22 required, found $$(node -v)."; exit 1; }
	@test -n "$$OPENAI_COMPATIBLE_API_KEY" || test -f "$$HOME/.openwiki/.env" || { \
	  echo >&2 "✘ OPENAI_COMPATIBLE_API_KEY is not set."; \
	  echo >&2 "   Provider, model and endpoint are already set in this Makefile;"; \
	  echo >&2 "   the key is the only thing missing. Either export it:"; \
	  echo >&2 "     export OPENAI_COMPATIBLE_API_KEY=<key>"; \
	  echo >&2 "   or store it in ~/.openwiki/.env (chmod 600)."; \
	  echo >&2 "   Never put it in the Makefile or any versioned file."; \
	  exit 1; }

docs-init: check-openwiki
	$(OPENWIKI) --init

docs: check-openwiki
	$(OPENWIKI) --update

docs-view: check-openwiki
	$(OPENWIKI) visualize openwiki

SKILLS_MARKETPLACE ?= Sincpro-SRL/sincpro_framework
SKILLS_PLUGIN := sincpro-framework@sincpro

skills-install:
	claude plugin marketplace add $(SKILLS_MARKETPLACE)
	claude plugin install $(SKILLS_PLUGIN)

skills-update:
	claude plugin marketplace update sincpro
	claude plugin update $(SKILLS_PLUGIN)

skills-validate:
	claude plugin validate .
	claude plugin validate .claude

format-yaml:
	@if command -v prettier > /dev/null; then \
		echo "Formatting YAML files with prettier..."; \
		prettier --write "**/*.yml" "**/*.yaml"; \
	else \
		echo "prettier not found. Install with: npm install -g prettier"; \
	fi
	@if command -v yamllint > /dev/null; then \
		echo "Linting YAML files with yamllint..."; \
		yamllint -f parsable sincpro_framework/settings/conf/*.yml tests/settings/resources/*.yml; \
	else \
		echo "yamllint not found. Install with: pip install yamllint"; \
	fi

format-python:
	poetry run autoflake --in-place --remove-unused-variables --remove-all-unused-imports --ignore-init-module-imports --exclude exceptions.py -r sincpro_framework
	poetry run autoflake --in-place --remove-unused-variables --remove-all-unused-imports --ignore-init-module-imports  -r tests
	poetry run isort sincpro_framework
	poetry run isort tests
	poetry run black sincpro_framework
	poetry run black tests
	make format-yaml

format: format-python format-yaml

ifeq ($(CHECKS),desktop)
verify-format: lint-desktop
else ifneq ($(CHECKS),unit)
verify-format:
	@echo "✔ It was checked on the push."
else
verify-format: format lint
	@if ! git diff --quiet; then \
	  echo >&2 "✘ El formateo ha modificado archivos. Por favor agrégalos al commit."; \
	  git --no-pager diff --name-only HEAD -- >&2; \
	  exit 1; \
	fi
	@echo "✔ Format and lint checks passed."
endif


lint:
	@echo "-------------"
	@echo "Main code"
	@echo "-------------"
	@echo
	@poetry run pyright sincpro_framework 
	@echo
	@echo "-------------"
	@echo "Tests"
	@echo "-------------"
	@poetry run pyright tests


clean-pyc:
	find . -type d -name '__pycache__' -exec rm -rf {} \; || exit 0
	find . -type f -iname '*.pyc' -delete || exit 0

build: configure-gemfury
	poetry build

update-version:
ifndef VERSION
	$(error VERSION is required. Usage: make update-version VERSION=1.2.3)
endif
	@echo "Updating version to $(VERSION) using Poetry..."
	poetry version $(VERSION)
	@echo "Version updated successfully"

# PyPI first: it takes the name of a file once and for ever, so a version it refuses is left on neither.
# What is there already is skipped: a run that stopped half way is run again.
publish: configure-gemfury
	poetry publish --build --skip-existing -u __token__ -p $(POETRY_PYPI_TOKEN)
	poetry publish --skip-existing -r fury

LOAD_ENTRIES ?= 25000

criteria-parity:
	@poetry run python tests/ddd/criteria/test_criteria_parity.py
	@echo "   the TypeScript package reads tests/ddd/criteria/criteria-parity.json: copy it over when it changes"

# What a client needs to speak the language of a criteria: the schema, the cases of what a filter
# keeps, what a reading answers — pages, groups, measures — and what a dynamic value reads to.
# Written here, committed, and copied to the TypeScript package when it is next door (CRITERIA_TS) —
# a file it produced itself would prove only that the code agrees with itself.
CRITERIA_TS ?= ../sincpro_criteria/packages/criteria

criteria-contract:
	@poetry run python tests/ddd/criteria/test_criteria_parity.py
	@poetry run python tests/ddd/criteria/test_criteria_answers.py
	@poetry run python tests/ddd/criteria/test_criteria_contract.py
	@poetry run python -m tests.ddd.metamodel.test_contract
	@if [ -d "$(CRITERIA_TS)" ]; then \
		cp tests/ddd/criteria/criteria.schema.json "$(CRITERIA_TS)/criteria.schema.json"; \
		cp tests/ddd/criteria/criteria-parity.json tests/ddd/criteria/criteria-answers.json tests/ddd/criteria/criteria-resolution.json "$(CRITERIA_TS)/tests/"; \
		cp tests/ddd/metamodel/contract-parity.json "$(CRITERIA_TS)/tests/"; \
		echo "   copied the contract into $(CRITERIA_TS)"; \
	else \
		echo "   $(CRITERIA_TS) not found: copy criteria.schema.json, criteria-parity.json, criteria-answers.json, criteria-resolution.json and contract-parity.json by hand"; \
	fi

# Every name a project may import and what it is: docs/public-names.md, read from the code. It writes the
# new ones and leaves the ones that are gone: taking a public name away is a line somebody takes out by hand.
public-names:
	@poetry run python -m tests.core.public_names

test: test-$(CHECKS)

# The unit tests, each file on one of WORKERS processes.
WORKERS ?= 4

# CI measures coverage once, from Python 3.14 on: before it, measuring branches doubles the time of
# the suite, and every Python runs the same tests.
MEASURES_COVERAGE = True
ifdef CI
MEASURES_COVERAGE = $(shell poetry run python -c 'import sys; print(sys.version_info >= (3, 14))')
endif

test-unit:
	poetry run pytest tests -m "not integration and not load and not desktop" --numprocesses=$(WORKERS) --dist=loadfile $(if $(filter True,$(MEASURES_COVERAGE)),$(COVERAGE_ARGS)) --durations=20 -rs

test-integration: test-on-servers test-latest-pydantic

# The unit tests once more and the ones of integration, on what a service is deployed with: PostgreSQL,
# Redis, Memcached and the TypeScript compiler. Docker chooses the ports and the names: two checkouts of
# one machine run it at once.
test-on-servers:
	@npm install --silent --no-save --no-package-lock --prefix .typescript typescript@5.9.3
	@set -e; \
	trap 'docker stop $$redis $$memcached $$postgres > /dev/null' EXIT; \
	redis=$$(docker run --detach --rm --publish 127.0.0.1::6379 redis:7-alpine); \
	memcached=$$(docker run --detach --rm --publish 127.0.0.1::11211 memcached:1.6-alpine); \
	postgres=$$(docker run --detach --rm --env POSTGRES_PASSWORD=test --publish 127.0.0.1::5432 postgres:16-alpine -c max_connections=300 -c fsync=off -c synchronous_commit=off); \
	for attempt in $$(seq 60); do \
		docker exec $$postgres pg_isready --host 127.0.0.1 --quiet && break; sleep 1; \
	done; \
	SINCPRO_REDIS_URL=redis://$$(docker port $$redis 6379)/0 \
	SINCPRO_TEST_MEMCACHED=$$(docker port $$memcached 11211) \
	SINCPRO_POSTGRES_URL=postgresql+psycopg://postgres:test@$$(docker port $$postgres 5432)/postgres \
	SINCPRO_TYPESCRIPT_COMPILER=$(CURDIR)/.typescript/node_modules/.bin/tsc \
	poetry run pytest tests -m "not load and not desktop" --numprocesses=$(WORKERS) --dist=loadfile --durations=20 -rs

# The unit tests on the newest pydantic 2, installed apart over the lock (`--upgrade` replaces what an
# earlier run left there): a pydantic release that breaks the framework fails here before the lock moves
# to it. pydantic 2.14 broke EntityCollection[X] for months while the lock still said 2.13 (#452). A lock
# already on the newest one has nothing more to run.
test-latest-pydantic:
	@poetry run python -m pip install --quiet --disable-pip-version-check --target .latest-pydantic --upgrade "pydantic>=2,<3"
	@locked=$$(poetry run python -c 'import pydantic; print(pydantic.VERSION)'); \
	latest=$$(PYTHONPATH=.latest-pydantic poetry run python -c 'import pydantic; print(pydantic.VERSION)'); \
	if [ "$$latest" = "$$locked" ]; then \
		echo "🧪 The lock is on the newest pydantic, $$latest"; \
	else \
		echo "🧪 Suite on pydantic $$latest"; \
		PYTHONPATH=.latest-pydantic poetry run pytest tests -m "not integration and not load and not desktop" --numprocesses=$(WORKERS) --dist=loadfile -q -p no:cacheprovider; \
	fi

test-load:
	SINCPRO_REALWORLD_ENTRIES=$(LOAD_ENTRIES) poetry run pytest tests -m load -p no:cacheprovider

# The desktop entrypoint on the system this runs on: its Python, its runtime in Rust, and three versions
# of an example shop built, installed, sold in, updated and broken for real. It opens windows, one at a
# time; a Linux with no screen is given one, and the bus of a session. The versions are left in
# SINCPRO_DESKTOP_BUILT_SHOP when it names a folder, and are not built again while they are there.
DESKTOP_RUNTIME := sincpro_framework/entrypoints/desktop/runtime/Cargo.toml
DESKTOP_SCREEN ?= $(if $(filter Linux,$(shell uname -s)),xvfb-run --auto-servernum dbus-run-session --)

prepare-desktop-environment:
	pipx install poetry
ifeq ($(shell uname -s),Linux)
	sudo apt-get update --quiet
	sudo apt-get install --yes --no-install-recommends \
	  libwebkit2gtk-4.1-dev librsvg2-dev patchelf file xdg-utils xvfb dbus libxtst6
endif

lint-desktop:
	cargo fmt --check --manifest-path $(DESKTOP_RUNTIME)
	cargo clippy --locked --all-targets --all-features --manifest-path $(DESKTOP_RUNTIME) -- --deny warnings

test-desktop: export SINCPRO_DESKTOP_EVERY_CUT = 1
test-desktop:
	cargo test --locked --lib --manifest-path $(DESKTOP_RUNTIME)
	poetry run pytest tests/entrypoints/desktop --ignore=tests/entrypoints/desktop/packed --numprocesses=$(WORKERS) --dist=loadfile -rs
	$(DESKTOP_SCREEN) poetry run pytest tests/entrypoints/desktop/packed --verbose --override-ini=faulthandler_timeout=1200 --durations=10 -rs

test-coverage: test-unit
	poetry run coverage html
	@echo "HTML coverage report: htmlcov/index.html"

test-coverage-open: test-coverage
	@if command -v open > /dev/null; then \
		open htmlcov/index.html; \
	else \
		xdg-open htmlcov/index.html; \
	fi

test_debug:
	poetry run pytest -vvs tests

test_one:
	poetry run pytest ${t} -vvs

clean-coverage:
	rm -rf htmlcov coverage.xml .coverage .coverage.*

.PHONY: install start clean criteria-parity criteria-contract public-names test test-unit test-integration test-on-servers test-latest-pydantic test-load prepare-desktop-environment lint-desktop test-desktop test-coverage test-coverage-open clean-coverage build format format-yaml format-all \
	docs docs-init docs-view check-openwiki skills-install skills-update skills-validate
