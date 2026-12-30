"""What a module built in layers offers: its domain and its entrypoints, and nothing else.

    from sincpro_framework.data_layer.store import KeyValueStore, Leases       its port, its entrypoint
    from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
                                                      an adapter, by whoever chooses it, from its file

Context: a service, an adapter or a piece of infrastructure is how a module does its work. On its door,
every project would be tied to it, and importing the module would load what most of them never use.
"""

from tests.core.public_names import defined_in, exported_names
from tests.docs.test_doc_imports import _imports as documented_imports

INSIDE = {"services", "adapters", "infrastructure"}
EXPORTED_FROM_INSIDE = {"sincpro_framework.data_layer.orm.Database"}
"""The connection every piece of the ORM stands on, and the first thing a project builds of it."""


def _layer(module: str, name: str) -> str | None:
    """The layer of `module` a name of its door is defined in, when it is an inner one."""
    inside = defined_in(module, name).removeprefix(module).strip(".").split(".")
    return next((one for one in inside if one in INSIDE), None)


def test_a_door_offers_the_domain_and_the_entrypoints_of_its_module():
    from_inside = {
        f"{package}.{name}"
        for package, name in exported_names()
        if _layer(package, name) is not None
    }

    assert sorted(from_inside - EXPORTED_FROM_INSIDE) == [], "import it from its own file"
    assert sorted(EXPORTED_FROM_INSIDE - from_inside) == [], "it is no exception any more"


def test_no_page_teaches_to_import_a_service():
    """A project calls a module by its entrypoints. An adapter is chosen, and is taught by its file."""
    taught = {
        f"{page}: {module}.{name}"
        for page, module, name in documented_imports()
        if ".services." in f"{module}."
    }

    assert sorted(taught) == []
