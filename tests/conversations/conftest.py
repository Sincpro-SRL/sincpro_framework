"""The repository each conversation test runs on: SQLite, and Postgres when one is given
(`SINCPRO_POSTGRES_URL`)."""

import pytest

from sincpro_framework.data_layer.orm import Repository
from tests.conversations.shop import DISCARDED, metadata
from tests.data_layer.orm.engines import ENGINES, fresh


@pytest.fixture(params=ENGINES, ids=lambda url: url.split(":")[0].split("+")[0])
def repository(request) -> Repository:
    DISCARDED.clear()
    return Repository(fresh(request.param, metadata))
