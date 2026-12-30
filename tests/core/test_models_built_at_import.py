"""Importing the framework builds no pydantic model that only an annotation names.

`CachePolicy[Any]` in a signature is a model of its own: pydantic builds it while the module is
imported, and on Python 3.12 looks for its docstrings through every frame of the stack — 5 to 10
milliseconds each, paid by every process and every command that imports the framework. In quotes, or
in a module that defers its annotations, it is a type and nothing else.
"""

import subprocess
import sys

IMPORT_EVERYTHING = """
import importlib
import pkgutil

from pydantic import BaseModel, RootModel

import sincpro_framework

for module in pkgutil.walk_packages(sincpro_framework.__path__, "sincpro_framework."):
    if ".migrations.environment" in module.name:
        continue  # Alembic runs it, nobody imports it
    try:
        importlib.import_module(module.name)
    except ImportError:
        pass  # an extra that is not installed


def under(model):
    for one in model.__subclasses__():
        yield one
        yield from under(one)


print("BUILT", *sorted({one.__name__ for one in under(BaseModel) if "[" in one.__name__}), sep=chr(10))
"""

NEEDED = {
    "ChatItem",  # a field of `ResponseChats`
    "ConversationItem",  # a field of `ResponseConversations`
    "RootModel",  # the base of `MultiLanguage` and of `Specification`
    "TimelineEntry",  # a field of `ResponseTimeline`
}
"""The base or the field of another model: pydantic needs them built."""


def test_importing_the_framework_builds_no_model_only_an_annotation_names():
    imported = subprocess.run(
        [sys.executable, "-c", IMPORT_EVERYTHING], capture_output=True, text=True, timeout=120
    )

    assert imported.returncode == 0, imported.stderr
    _, _, listed = imported.stdout.partition("BUILT\n")
    built = {name for name in listed.splitlines() if name.split("[")[0] not in NEEDED}
    assert not built, f"in quotes where a signature names them: {sorted(built)}"
