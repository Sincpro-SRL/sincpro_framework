"""A name a project imports does not disappear from one version to the next in silence.

`public-names.txt` holds every one, a name to a line: what each package lists in `__all__`, what it
loads lazily, and what the README, the docs and the skills teach to import from a module. The file
is committed, so a public name taken away is a line somebody took out by hand, in sight of whoever
reads the pull request — and not a service that stops starting when it takes the next version.
`make public-names` writes the new ones and leaves the ones that are gone.
"""

import ast
from pathlib import Path

import sincpro_framework
from tests.docs.test_doc_imports import _imports as documented_imports
from tests.runtime.test_exported_names import _answered_lazily as answered_lazily

PACKAGE = Path(sincpro_framework.__file__).parent
WRITTEN = Path(__file__).parent / "public-names.txt"


def _listed(module: ast.Module) -> set[str]:
    """The names of a package's `__all__`, without importing it: one behind an extra needs none."""
    return {
        name.value
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(one, ast.Name) and one.id == "__all__" for one in node.targets)
        for name in ast.walk(node.value)
        if isinstance(name, ast.Constant) and isinstance(name.value, str)
    }


def public_names() -> set[str]:
    """Every name a project may import, with the module it is imported from.

    1. What each package lists in its `__all__`, and what it loads lazily.
    2. What the pages teach to import from any other module — `exceptions`, the decorators of the
       wires.
    """
    names, packages = set(), set()
    for path in PACKAGE.rglob("__init__.py"):
        module = ast.parse(path.read_text())
        listed = _listed(module)
        if listed:
            package = ".".join(path.parent.relative_to(PACKAGE.parent).parts)
            packages.add(package)
            names |= {f"{package}.{name}" for name in listed | answered_lazily(module)}
    return names | {
        f"{module}.{name}"
        for _, module, name in documented_imports()
        if module not in packages
    }


def written_names() -> set[str]:
    return set(WRITTEN.read_text().split()) if WRITTEN.exists() else set()


def test_no_public_name_is_gone() -> None:
    gone = sorted(written_names() - public_names())
    assert not gone, (
        f"a project that imports {', '.join(gone)} would stop starting with this version. Keep "
        "the name answering, or take its line out of public-names.txt and say it in the title "
        "of the pull request: `major(…)`"
    )


def test_every_public_name_is_written_down() -> None:
    new = sorted(public_names() - written_names())
    assert not new, f"run `make public-names` to write {', '.join(new)}"


if __name__ == "__main__":
    WRITTEN.write_text(
        "".join(f"{one}\n" for one in sorted(written_names() | public_names()))
    )
    print(f"wrote {WRITTEN}")
