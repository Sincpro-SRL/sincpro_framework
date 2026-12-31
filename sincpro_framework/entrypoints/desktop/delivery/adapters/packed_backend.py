"""The backend as a program that needs no Python on the machine: packed with PyInstaller.

Context: PyInstaller reads the code to know what it imports. What it does not see is a module that
is imported by a name made up at runtime, and a file that is read. The first ones come from the
inspection, which imported the project for real; the files are the migrations, the ones of the
manifest and the two the framework reads. It also packs whatever it finds installed, so it is told
what the project does not need. And it packs what the code was compiled to, never the code: the
conditions and the formulas, which are read from their text, travel in a file of their own.
"""

import re
import shutil
import sys
from collections.abc import Collection, Iterable, Iterator
from importlib.util import decode_source
from pathlib import Path

import sincpro_framework
from sincpro_framework.ddd.criteria.domain.written import WRITTEN_MODULES, WrittenModule
from sincpro_framework.entrypoints.desktop.core.entrypoint.packed import WRITTEN_FUNCTIONS
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.inspection import Inspection
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.installed_packages import (
    not_needed,
)
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.tools import run_tool

START = """\
\"\"\"The start of the packed backend, written by `build`.\"\"\"

import sys
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.entrypoint.packed import main

sys.exit(main(Path(sys._MEIPASS) / "application.json", sys.argv[1:]))
"""
START_IMPORTS = "sincpro_framework.entrypoints.desktop.core.entrypoint.packed"
"""What the start imports: PyInstaller reads its hook, whatever the project is."""

FRAMEWORK_FILES = (
    Path("settings/conf"),
    Path("data_layer/orm/sqlalchemy/adapters/migrations/environment"),
)
"""The folders of the framework with files it reads: its own settings, and what Alembic runs."""

LEFT_OUT = (
    "sincpro_framework.entrypoints.desktop.__main__",
    "sincpro_framework.entrypoints.desktop.delivery",
    "sincpro_framework.test_environment.unit",
    "sincpro_framework.test_environment",
    "IPython",
    "PyInstaller",
    "_pytest",
    "conftest",
    "playwright",
    "pytest",
    "selenium",
    "tests",
)
"""What builds, what tests and the console of who programs: no customer has it."""

EXCLUDED = re.compile(r"^excluded module named '?([\w.]+)'? - imported by (.+)$", re.M)
"""What PyInstaller writes of a module it was told to leave out: its name, and who imports it."""
IMPORTER = re.compile(r"([\w.]+) \(([^)]*)\)")
"""Each one who imports it, with how: `shop.sales (delayed, optional)`."""


def _is_of_the_project(module: str, backend: Path) -> bool:
    """Whether the code of a module is in the folder of the project's own, `backend`."""
    first = module.partition(".")[0]
    return any((backend / f"{first}{ending}").exists() for ending in ("", ".py"))


def is_left_out(module: str, backend: Path) -> bool:
    """Whether a module builds or tests: one of those above, or a test the project has among its
    own modules, in `backend`."""
    if any(module == name or module.startswith(f"{name}.") for name in LEFT_OUT):
        return True
    return _is_of_the_project(module, backend) and any(
        part in ("tests", "conftest") or part.startswith("test_")
        for part in module.split(".")
    )


def used_and_not_declared(report: str, others: Collection[str], backend: Path) -> list[str]:
    """What the project imports of `others`, the packages it does not declare, by what PyInstaller
    reports. An import inside a `try` is an option: that code goes on without it.

    excluded module named pandas - imported by shop.sales (delayed)            ->  "shop.sales imports pandas"
    excluded module named polars - imported by shop.sales (delayed, optional)  ->  nothing
    """
    return [
        f"{importer} imports {module}"
        for module, importers in EXCLUDED.findall(report)
        for importer, how in IMPORTER.findall(importers)
        if module.partition(".")[0] in others
        and "optional" not in how
        and _is_of_the_project(importer, backend)
    ]


def _repeated(option: str, values: Iterable[str]) -> Iterator[str]:
    """`--paths a --paths b`: each value with its option before."""
    for value in values:
        yield from (option, value)


def _files(project: Project, inspection: Inspection, facts: Path) -> Iterator[str]:
    """Every file that travels beside the modules, as `where it is:where it goes`."""
    framework = Path(sincpro_framework.__file__).parent
    backend = project.path(project.manifest.backend_folder)
    for folder in FRAMEWORK_FILES:
        yield f"{framework / folder}:{Path('sincpro_framework') / folder}"
    for packed in inspection.migrations:
        yield f"{packed.folder}:{packed.place}"
    for written in project.manifest.backend_files:
        file = project.path(written)
        place = file.relative_to(backend)
        yield f"{file}:{place if file.is_dir() else place.parent}"
    yield f"{facts}:."
    if project.manifest.settings is not None:
        yield f"{project.path(project.manifest.settings)}:."


def packed_modules(program: Path) -> list[str]:
    """The name of every module inside a packed program."""
    from PyInstaller.archive.readers import CArchiveReader

    return list(CArchiveReader(str(program)).open_embedded_archive("PYZ.pyz").toc)


def _source_of(module: str, roots: Iterable[Path]) -> bytes | None:
    """The source of a module, in the first folder that has it and, with both, of the package, as Python
    imports it; `None` for one that has none, as those written in C."""
    for root in roots:
        place = root.joinpath(*module.split("."))
        for file in (place / "__init__.py", place.with_name(f"{place.name}.py")):
            if file.is_file():
                return file.read_bytes()
    return None


def written_functions(packed: Iterable[str], backend: Path) -> dict[str, WrittenModule]:
    """The conditions and the formulas of what was `packed`, by the name of each module: of every one of
    the project, in `backend`, and of the others, the ones that name the framework.

    readonly_when=lambda sale: When(sale.paid > 0, sale.lines)  ->  {"shop.sales": its text and its place}
    """
    installed = [Path(root) for root in sys.path if root]
    found: dict[str, WrittenModule] = {}
    for module in packed:
        if module.partition(".")[0] in sys.stdlib_module_names:
            continue
        source = _source_of(module, [backend, *installed])
        is_theirs = _is_of_the_project(module, backend)
        if source is None or not (is_theirs or b"sincpro_framework" in source):
            continue
        written = WrittenModule.of(decode_source(source))
        if written != WrittenModule():
            found[module] = written
    return found


def pack_backend(project: Project, inspection: Inspection, icon: Path) -> Path:
    """Pack the backend in `program/backend`; answers its executable.

    1. What it is, beside it: its facts, and the template of `desktop.yml`.
    2. What the inspection saw, in a hook of PyInstaller: they are hundreds of modules, and a
       command of Windows has a limit of 32,767 characters.
    3. PyInstaller, with nothing that builds or tests, nor what is installed and the project does not
       ask for. One that its code imports and it does not declare is refused: a customer would find
       out.
    4. What this machine had compiled, left out: it says the folders of who built it.
    5. The names of what was packed, read back: one that tests is refused.
    6. The text of the conditions and the formulas of what was packed, beside the facts: the start
       reads them, for a pack has only what they were compiled to.
    Final: the folder of before is replaced whole.
    """
    modules = project.path(project.manifest.backend_folder)
    work = project.work / "backend"
    work.mkdir(parents=True, exist_ok=True)
    start, facts = work / "start.py", work / "application.json"
    start.write_text(START, encoding="utf-8")
    facts.write_text(project.facts.model_dump_json(indent=2), encoding="utf-8")

    seen = [module for module in inspection.modules if not is_left_out(module, modules)]
    hooks = work / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / f"hook-{START_IMPORTS}.py").write_text(f"hiddenimports = {seen}\n", "utf-8")

    collected = project.manifest.collected_packages
    others = (
        not_needed(project.requirements, [*seen, *collected]) if project.requirements else []
    )

    # What loads its parts by their name.
    uses_auth = any(module.startswith("sincpro_framework.plugins.auth") for module in seen)
    by_name = ["sincpro_framework.plugins.auth"] if uses_auth else []
    options = [
        *("--name", project.backend_name, "--console", "--noconfirm", "--noupx"),
        *("--log-level", "WARN", "--icon", str(icon), "--python-option", "X utf8"),
        *("--distpath", str(work / "packed"), "--workpath", str(work / "analysis")),
        *("--specpath", str(work), "--paths", str(modules)),
        *("--additional-hooks-dir", str(hooks)),
        *_repeated("--collect-submodules", by_name),
        *_repeated("--collect-all", collected),
        *_repeated("--exclude-module", [*LEFT_OUT, *others]),
        *_repeated("--add-data", _files(project, inspection, facts)),
    ]
    command = [sys.executable, "-m", "PyInstaller", *options, str(start)]
    run_tool(command, project.folder, project.work / "logs" / "backend.log")

    report = work / "analysis" / project.backend_name / f"warn-{project.backend_name}.txt"
    undeclared = used_and_not_declared(report.read_text(encoding="utf-8"), others, modules)
    if undeclared:
        raise exceptions.DeliveryRefused(
            f"the program would not have what its own code uses: {', '.join(undeclared)}. Add it to "
            "the dependencies of `pyproject.toml`; what is not there is not packed"
        )

    backend = project.program / "backend"
    shutil.rmtree(backend, ignore_errors=True)
    backend.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(work / "packed" / project.backend_name, backend)
    for compiled in list(backend.rglob("__pycache__")):
        shutil.rmtree(compiled)
    ending = ".exe" if sys.platform == "win32" else ""
    executable = backend / f"{project.backend_name}{ending}"
    packed = packed_modules(executable)
    tests = [module for module in packed if is_left_out(module, modules)]
    if tests:
        raise exceptions.DeliveryRefused(
            f"the program would carry what tests it: {', '.join(sorted(tests)[:10])}. Something of "
            f"{project.manifest.backend_folder} imports it"
        )
    carried = WRITTEN_MODULES.dump_json(written_functions(packed, modules))
    (backend / "_internal" / WRITTEN_FUNCTIONS).write_bytes(carried)
    return executable
