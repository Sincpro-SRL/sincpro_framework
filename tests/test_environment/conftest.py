import pytest

from sincpro_framework.test_environment import TestEnvironment

from .declared_environment import declare_environment
from .payments_application import Application, build_application


@pytest.fixture(autouse=True)
def declared_target(monkeypatch):
    monkeypatch.setenv("SINCPRO_TEST_TARGET", "local")


@pytest.fixture
def application(tmp_path) -> Application:
    return build_application(f"sqlite:///{tmp_path / 'payments.sqlite3'}")


@pytest.fixture
def environment(application):
    declared: TestEnvironment = declare_environment(application)
    assert declared.check_readiness().missing == []
    yield declared
    declared.close()
