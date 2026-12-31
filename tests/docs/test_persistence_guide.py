"""The examples people copy from run, exactly as written.

docs/core/persistence/guide.md and docs/core/interceptors.md each run block after block as one
program, and the two README examples
run on their own. Each is written to a real module and imported: a `DataTransferObject` reads
its field docstrings from the source, so code with no file behind it would not even define.
"""

import importlib.util
import os
import re
import sys
import traceback
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).parents[2]
GUIDE = ROOT / "docs" / "core" / "persistence" / "guide.md"
HOOKS = ROOT / "docs" / "core" / "persistence" / "hooks.md"
RULES = ROOT / "docs" / "core" / "persistence" / "rules.md"
TRANSACTIONS = ROOT / "docs" / "core" / "persistence" / "transactions.md"
INTERCEPTORS = ROOT / "docs" / "core" / "interceptors.md"
EXTENDING = ROOT / "docs" / "core" / "composition.md"
FEATURES = ROOT / "docs" / "core" / "features.md"
ARCHITECTURE = ROOT / "docs" / "core" / "application-architecture.md"
ERROR_HANDLERS = ROOT / "docs" / "core" / "failures.md"
CONTEXT = ROOT / "docs" / "core" / "context.md"
OUTCOMES = ROOT / "docs" / "core" / "outcomes.md"
INCOMES = ROOT / "docs" / "core" / "incomes.md"
PIPELINES = ROOT / "docs" / "application_components" / "pipelines.md"
LEASES = ROOT / "docs" / "application_components" / "reliability" / "leases.md"
DRAFTS = ROOT / "docs" / "application_components" / "drafts.md"
SESSIONS = ROOT / "docs" / "application_components" / "identity" / "sessions.md"
DRY_RUN = ROOT / "docs" / "application_components" / "dry-run.md"
CIRCUIT_BREAKER = (
    ROOT / "docs" / "application_components" / "reliability" / "circuit-breaker.md"
)
HTTP_CLIENT = ROOT / "docs" / "application_components" / "reliability" / "http-client.md"
RATE_LIMIT = ROOT / "docs" / "application_components" / "reliability" / "rate-limits.md"
ASYNC_THREADS = ROOT / "docs" / "core" / "async.md"
CRON = ROOT / "docs" / "entrypoints" / "cron.md"
MIGRATIONS = ROOT / "docs" / "core" / "persistence" / "migrations.md"
EXTENSIONS = ROOT / "docs" / "core" / "persistence" / "extensions.md"
EXTENSIONS_EXAMPLE = ROOT / "docs" / "core" / "persistence" / "extension-example.md"
DATA_ANALYSIS = ROOT / "docs" / "application_components" / "analytics.md"
RUNTIME_USE_CASES = ROOT / "docs" / "application_components" / "runtime-use-cases.md"
BROKERS = ROOT / "docs" / "application_components" / "brokers.md"
CACHE = ROOT / "docs" / "application_components" / "reliability" / "cache.md"
IDEMPOTENCY = ROOT / "docs" / "application_components" / "reliability" / "idempotency.md"
OBJECT_STORAGE = ROOT / "docs" / "application_components" / "object-storage.md"
MONEY = ROOT / "docs" / "core" / "money.md"
BY_TENANT = ROOT / "docs" / "core" / "by-tenant.md"
AUTH = ROOT / "docs" / "application_components" / "identity" / "README.md"
AUTH_CHOOSING = ROOT / "docs" / "application_components" / "identity" / "choosing.md"
AUTH_SERVER = ROOT / "docs" / "application_components" / "identity" / "authentication.md"
AUTH_GRANTS = ROOT / "docs" / "application_components" / "identity" / "grants.md"
AUTH_CLIENT = ROOT / "docs" / "application_components" / "identity" / "oauth-client.md"
AUTH_ACCOUNTS = ROOT / "docs" / "application_components" / "identity" / "accounts.md"
REST = ROOT / "docs" / "entrypoints" / "rest.md"
FASTAPI = ROOT / "docs" / "entrypoints" / "fastapi.md"
FIRST_SERVICE = ROOT / "docs" / "entrypoints" / "first-service.md"
CHANGES = ROOT / "docs" / "entrypoints" / "changes.md"
RESOURCES = ROOT / "docs" / "entrypoints" / "resources.md"
READINESS = ROOT / "docs" / "entrypoints" / "readiness.md"
METRICS = ROOT / "docs" / "application_components" / "metrics.md"
SPAN_ATTRIBUTES = ROOT / "docs" / "application_components" / "span-attributes.md"
TEST_ENVIRONMENT = ROOT / "docs" / "application_components" / "test-environment.md"
README = ROOT / "README.md"
PYTHON_BLOCK = re.compile(r"```python\n(.*?)```", re.S)


def _import_as_module(name: str, source: str, folder: Path) -> None:
    path = folder / f"{name}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        with patch.dict(os.environ):  # a page writes in it, as a project would
            spec.loader.exec_module(module)
    finally:
        del sys.modules[name]


def _failing_line(error: Exception, path: Path) -> int:
    frames = [f for f in traceback.extract_tb(error.__traceback__) if f.filename == str(path)]
    return frames[-1].lineno or 0 if frames else 0


@pytest.mark.parametrize(
    "page",
    [
        TEST_ENVIRONMENT,
        GUIDE,
        HOOKS,
        RULES,
        TRANSACTIONS,
        INTERCEPTORS,
        EXTENDING,
        FEATURES,
        ARCHITECTURE,
        ERROR_HANDLERS,
        CONTEXT,
        OUTCOMES,
        INCOMES,
        PIPELINES,
        LEASES,
        DRAFTS,
        SESSIONS,
        DRY_RUN,
        CIRCUIT_BREAKER,
        HTTP_CLIENT,
        RATE_LIMIT,
        ASYNC_THREADS,
        CRON,
        MIGRATIONS,
        EXTENSIONS,
        EXTENSIONS_EXAMPLE,
        DATA_ANALYSIS,
        RUNTIME_USE_CASES,
        BROKERS,
        CACHE,
        IDEMPOTENCY,
        OBJECT_STORAGE,
        MONEY,
        BY_TENANT,
        AUTH,
        AUTH_CHOOSING,
        AUTH_SERVER,
        AUTH_GRANTS,
        AUTH_CLIENT,
        AUTH_ACCOUNTS,
        ROOT / "docs" / "application_components" / "identity" / "tenancy.md",
        REST,
        FASTAPI,
        FIRST_SERVICE,
        ROOT / "docs" / "entrypoints" / "mcp.md",
        ROOT / "docs" / "entrypoints" / "grpc.md",
        ROOT / "docs" / "entrypoints" / "rpc.md",
        ROOT / "docs" / "entrypoints" / "queue.md",
        ROOT / "docs" / "entrypoints" / "workers.md",
        ROOT / "docs" / "entrypoints" / "deployment.md",
        ROOT / "docs" / "entrypoints" / "desktop.md",
        ROOT / "docs" / "application_components" / "events.md",
        ROOT / "docs" / "application_components" / "operate.md",
        ROOT / "docs" / "application_components" / "conversations.md",
        ROOT / "docs" / "application_components" / "interactions.md",
        ROOT / "docs" / "application_components" / "records.md",
        ROOT / "docs" / "entrypoints" / "remote-contexts.md",
        ROOT / "docs" / "core" / "domain.md",
        ROOT / "docs" / "core" / "introspection.md",
        ROOT / "docs" / "core" / "language.md",
        ROOT / "docs" / "core" / "settings.md",
        ROOT / "docs" / "core" / "persistence" / "criteria.md",
        ROOT / "docs" / "core" / "persistence" / "access.md",
        ROOT / "docs" / "core" / "persistence" / "active-record.md",
        ROOT / "docs" / "entrypoints" / "contracts.md",
        ROOT / "docs" / "application_components" / "registry.md",
        ROOT / "docs" / "application_components" / "architecture-map.md",
        ROOT / "docs" / "application_components" / "aws.md",
        ROOT / "docs" / "core" / "execution.md",
        ROOT / "docs" / "core" / "signals.md",
        ROOT / "docs" / "application_components" / "observability.md",
        CHANGES,
        RESOURCES,
        READINESS,
        ROOT / "docs" / "entrypoints" / "custom-transport.md",
        ROOT / "docs" / "entrypoints" / "python-client.md",
        METRICS,
        SPAN_ATTRIBUTES,
    ],
    ids=lambda page: page.parent.name + "/" + page.name,
)
def test_every_block_of_a_runnable_page_runs(page, tmp_path, monkeypatch):
    if page == ROOT / "docs" / "entrypoints" / "mcp.md":
        pytest.importorskip("fastmcp")
    if page in (
        ROOT / "docs" / "application_components" / "operate.md",
        ROOT / "docs" / "entrypoints" / "remote-contexts.md",
    ):
        pytest.importorskip("grpc")
    if page == ROOT / "docs" / "entrypoints" / "queue.md":
        pytest.importorskip("faststream")
    if page == TEST_ENVIRONMENT:
        pytest.importorskip("sqlalchemy")
        monkeypatch.setenv("SINCPRO_TEST_TARGET", "local")
    monkeypatch.chdir(tmp_path)
    blocks = PYTHON_BLOCK.findall(page.read_text())
    assert blocks, f"{page.name} has no python blocks"
    starts = []
    source = ""
    for block in blocks:
        starts.append(source.count("\n") + 1)
        source += block + "\n"

    # Stored use cases import their example module, so its name must be a Python identifier.
    module = f"docs_{page.stem.replace('-', '_')}"
    try:
        _import_as_module(module, source, tmp_path)
    except Exception as error:
        line = _failing_line(error, tmp_path / f"{module}.py")
        number = max(i for i, start in enumerate(starts, 1) if start <= max(line, 1))
        pytest.fail(
            f"block {number} of {page.name} failed: {error!r}\n\n{blocks[number - 1]}"
        )


def test_the_readme_quick_start_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    quick_start = PYTHON_BLOCK.findall(README.read_text())[0]

    _import_as_module("readme_quick_start", quick_start, tmp_path)

    assert "txn-tok_visa-120.50" in capsys.readouterr().out


def test_the_readme_persistence_example_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    readme = README.read_text()
    section = readme[readme.index("## Persistence (ORM)\n\n`sincpro_framework.ddd`") :]
    example = PYTHON_BLOCK.findall(section)[0]

    _import_as_module("readme_persistence", example, tmp_path)

    assert "['Coffee']" in capsys.readouterr().out
