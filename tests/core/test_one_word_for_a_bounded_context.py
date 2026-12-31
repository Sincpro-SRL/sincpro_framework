"""A bounded context has one name in a signature: `bounded_context` for the object or for its name,
`bounded_contexts` for several. `context` is the context of what is running, and a bus is what takes a
DTO to its use case, so neither holds one."""

import ast
import pathlib

PACKAGE = pathlib.Path(__file__).parents[2] / "sincpro_framework"
OTHER_WORDS = {"bus", "buses", "framework", "framework_instance", "instance", "instances"}
OF_THE_EXECUTION = {"context", "contexts"}


def _parameters() -> list[tuple[str, str, str]]:
    """Every parameter of the package: where it is, its name and its type as it is written."""
    return [
        (
            f"{file.relative_to(PACKAGE)}:{function.lineno} {function.name}",
            one.arg,
            ast.unparse(one.annotation).strip("'\"") if one.annotation else "",
        )
        for file in sorted(PACKAGE.rglob("*.py"))
        for function in ast.walk(ast.parse(file.read_text(encoding="utf-8")))
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        for one in (
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        )
    ]


def test_what_receives_a_bounded_context_calls_it_so():
    assert [
        f"{where}({name}: {written})"
        for where, name, written in _parameters()
        if written.startswith("BoundedContext") and name in OTHER_WORDS | OF_THE_EXECUTION
    ] == []


def test_context_is_never_the_name_of_a_bounded_context():
    assert [
        f"{where}({name}: {written})"
        for where, name, written in _parameters()
        if name in OF_THE_EXECUTION and written.split(" | ")[0] == "str"
    ] == []
