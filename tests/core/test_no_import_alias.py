"""Nothing is imported under another name, in the package, in its tests and in what the guide teaches.

    from sqlalchemy import event as engine_event        ->  refused
    import sqlalchemy as sa                             ->  refused
    from sincpro_framework import Feature as _Feature   ->  a bounded context's `framework.py`

A thing that needs a second name has a bad one, or two things share it. The one exception is the base
a bounded context writes over the framework's: it takes its name, so the framework's needs another on
that line.
"""

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
A_CONTEXT_WRITES_ITS_OWN = {"Feature", "ApplicationService", "Interceptor", "Hook", "Cron"}
PYTHON_BLOCK = re.compile(r"```python\n(.*?)```", re.DOTALL)
IMPORT = re.compile(r"^\s*(?:from\s+[\w.]+\s+)?import\b.*$", re.MULTILINE)
RENAMED = re.compile(r"\b(\w+(?:\.\w+)*) as (\w+)")
INSIDE_OF_PARENTHESES = re.compile(r"import \(([^)]*)\)")


def _tracked(*patterns: str) -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return [ROOT / name for name in listed.stdout.split("\n") if (ROOT / name).is_file()]


def _is_the_base_of_a_context(name: str, alias: str) -> bool:
    return name in A_CONTEXT_WRITES_ITS_OWN and alias == f"_{name}"


def test_no_module_imports_a_thing_under_another_name() -> None:
    renamed = [
        f"{path.relative_to(ROOT)}:{node.lineno} {one.name} as {one.asname}"
        for path in _tracked("sincpro_framework/*.py", "tests/*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Import | ast.ImportFrom)
        for one in node.names
        if one.asname and not _is_the_base_of_a_context(one.name, one.asname)
    ]
    assert renamed == []


def test_no_page_teaches_to_import_a_thing_under_another_name() -> None:
    renamed = [
        f"{path.relative_to(ROOT)} {name} as {alias}"
        for path in _tracked("docs/*.md", ".claude/*.md", "README.md")
        for block in PYTHON_BLOCK.findall(path.read_text(encoding="utf-8"))
        for written in (*IMPORT.findall(block), *INSIDE_OF_PARENTHESES.findall(block))
        for name, alias in RENAMED.findall(written.split("#")[0])
        if not _is_the_base_of_a_context(name, alias)
    ]
    assert renamed == []
