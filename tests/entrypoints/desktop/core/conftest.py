import pytest

from tests.entrypoints.desktop.core.shop import write_releases


@pytest.fixture(scope="session")
def releases(tmp_path_factory):
    """The migrations of every release of the shop, as the steps their developers wrote."""
    folder = tmp_path_factory.mktemp("releases")
    write_releases(folder)
    return folder
