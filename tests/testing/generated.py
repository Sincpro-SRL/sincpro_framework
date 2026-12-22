"""The Python client of a testing proxy, generated as a project generates it and imported."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from sincpro_framework.service_client.generation import write_client
from sincpro_framework.testing import TestingProxy


def generated_client(contract: Path, folder: Path) -> ModuleType:
    """The module of the client of the contract file `contract`, written in `folder`."""
    path = write_client(contract, folder)
    specification = importlib.util.spec_from_file_location(path.stem, path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    sys.modules[path.stem] = module
    specification.loader.exec_module(module)
    return module


def client_module(proxy: TestingProxy, folder: Path) -> Any:
    """The module of the client of `proxy`."""
    return generated_client(proxy.export_contract(folder), folder)
