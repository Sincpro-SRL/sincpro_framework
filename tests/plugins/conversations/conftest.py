"""The repository each conversation test runs on: SQLite, and Postgres when one is given
(`SINCPRO_POSTGRES_URL`)."""

import pytest

from sincpro_framework.data_layer.orm import Repository
from tests.data_layer.orm.engines import ENGINES, fresh
from tests.plugins.conversations.shop import DISCARDED, metadata


@pytest.fixture(params=ENGINES)
def repository(request) -> Repository:
    DISCARDED.clear()
    return Repository(fresh(request.param, metadata))
