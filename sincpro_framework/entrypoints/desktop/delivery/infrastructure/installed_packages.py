"""What is installed on the machine that builds, and the program does not need.

Context: PyInstaller follows every import it reads, one inside a function too, and packs what it finds
installed. Who builds has more than a customer needs: what tests the project, its tools, the extras of
another product. Each one is more to download, and one that was built for a newer system than the
customer's does not open.
"""

from collections.abc import Iterable
from importlib.metadata import PackageNotFoundError, distribution, packages_distributions

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def _with_what_they_need(requirements: Iterable[str]) -> set[str]:
    """The packages that some requirements name, and whatever each one needs on this machine."""
    found: set[tuple[str, str]] = set()
    waiting = [Requirement(one) for one in requirements]
    while waiting:
        asked = waiting.pop()
        name = canonicalize_name(asked.name)
        for extra in ("", *asked.extras):
            if (name, extra) in found:
                continue
            found.add((name, extra))
            try:
                needs = distribution(name).requires or []
            except PackageNotFoundError:
                continue
            waiting += [
                one
                for one in map(Requirement, needs)
                if one.marker is None or one.marker.evaluate({"extra": extra})
            ]
    return {name for name, _ in found}


def not_needed(requirements: Iterable[str], loaded: Iterable[str]) -> list[str]:
    """The packages that are installed, by the name they are imported with, that neither `requirements`
    nor the modules `loaded` with the project ask for, themselves or through another one.

    not_needed(["sincpro-framework[desktop]"], ["shop.sales", "rich.console"])
        ->  ["_pytest", "caio", "fastmcp", "pandas", …]            and not `sqlalchemy`, nor `rich`

    1. What `requirements` ask for, and what each one needs.
    2. The same for what was loaded and none of them brings. Several packages may share a name, as
       those of `opentelemetry` do: with one that is asked for, the others are not.
    Final: the rest of what is installed.
    """
    installed = {
        package: {canonicalize_name(name) for name in brought_by}
        for package, brought_by in packages_distributions().items()
    }
    needed = _with_what_they_need(requirements)
    for package in {module.partition(".")[0] for module in loaded}:
        brought_by = installed.get(package, set())
        if not needed & brought_by:
            needed |= _with_what_they_need(brought_by)
    return sorted(
        package for package, brought_by in installed.items() if not needed & brought_by
    )
