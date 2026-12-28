"""`ParsedExpression`: a lambda a client sent, read node by node and never handed to Python to execute.

    parsed = ParsedExpression.parse('lambda request: {"approved": request.amount < 100}')
    parsed.parameters                      ->  ["request"]
    parsed.evaluate({"request": …}, {})   ->  {"approved": True}

Context: Python has no safe way to execute code it does not trust; what `eval` is denied by name is
reached through an attribute. So nothing is executed: each node this module knows is computed here,
and any other is refused when the patch is applied. An attribute is a field of a DTO, a dataclass
or a mapping, never a method; a call is one of the functions it is given.
"""

import ast
import dataclasses
import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from sincpro_framework.test_environment.domain import exceptions

MAXIMUM_LENGTH = 4000
"""How long an expression may be: more than that is a function."""

OPERATIONS: dict[type[ast.AST], Callable[..., Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
    ast.In: lambda one, many: one in many,
    ast.NotIn: lambda one, many: one not in many,
    ast.Not: operator.not_,
    ast.USub: operator.neg,
}
CONVERSIONS: dict[int, Callable[[Any], str]] = {-1: str, 115: str, 114: repr, 97: ascii}
"""What `!s`, `!r` and `!a` do to a value inside an f-string, by the number `ast` gives them."""
MAXIMUM_DIGITS = 1000
"""How large a number an expression makes: `int(Decimal("1e999999999"))` would never end."""


def _within_limits(digits: int) -> None:
    if abs(digits) > MAXIMUM_DIGITS:
        raise exceptions.InvalidMonkeyPatch(
            f"an expression makes numbers of {MAXIMUM_DIGITS} digits at most"
        )


def _decimal(value: Any = 0) -> Decimal:
    made = Decimal(value)
    if made.is_finite():
        _within_limits(made.adjusted())
    return made


def _integer(value: Any = 0) -> int:
    if isinstance(value, Decimal) and value.is_finite():
        _within_limits(value.adjusted())
    return int(value)


def _rounded(value: Any, digits: int | None = None) -> Any:
    if digits is None:
        if isinstance(value, Decimal) and value.is_finite():
            _within_limits(value.adjusted())
        return round(value)
    _within_limits(digits)
    return round(value, digits)


PLAIN_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "len": len,
    "str": str,
    "int": _integer,
    "float": float,
    "bool": bool,
    "round": _rounded,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "sorted": sorted,
    "Decimal": _decimal,
}
GIVEN_FUNCTIONS = ("raise_error", "write_log", "call_original")
"""What the patch gives an expression, beside the plain functions."""
NUMBERS = (int, float, Decimal)


def _refused(node: ast.AST) -> exceptions.InvalidMonkeyPatch:
    return exceptions.InvalidMonkeyPatch(
        f"a Python expression does not take {type(node).__name__}: it reads its arguments, "
        f"compares, computes, builds dictionaries and lists, and calls "
        f"{', '.join((*GIVEN_FUNCTIONS, *PLAIN_FUNCTIONS))}. Anything else is a PythonFunction"
    )


def _check(node: ast.AST, names: set[str]) -> None:
    """Refuse what is not known, before the patch is applied."""
    match node:
        case ast.Constant():
            return
        case ast.Name():
            if node.id not in names:
                raise exceptions.InvalidMonkeyPatch(
                    f"{node.id!r} is no parameter of the expression: it has "
                    f"{', '.join(sorted(names)) or 'none'}"
                )
        case ast.Attribute():
            if node.attr.startswith("_"):
                raise _refused(node)
            _check(node.value, names)
        case ast.Call():
            called = node.func.id if isinstance(node.func, ast.Name) else ""
            if called not in PLAIN_FUNCTIONS and called not in GIVEN_FUNCTIONS:
                raise _refused(node)
            if node.keywords:
                raise exceptions.InvalidMonkeyPatch(
                    f"{called} takes its arguments by position"
                )
            for argument in node.args:
                _check(argument, names)
        case ast.BinOp() | ast.UnaryOp():
            if type(node.op) not in OPERATIONS:
                raise _refused(node.op)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    _check(child, names)
        case ast.Dict():
            for key, value in zip(node.keys, node.values, strict=True):
                if key is None:
                    raise _refused(node)
                _check(key, names)
                _check(value, names)
        case (
            ast.Subscript()
            | ast.List()
            | ast.Tuple()
            | ast.BoolOp()
            | ast.Compare()
            | ast.IfExp()
            | ast.JoinedStr()
        ):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    _check(child, names)
        case ast.FormattedValue():
            if node.format_spec is not None:
                raise _refused(node.format_spec)
            _check(node.value, names)
        case _:
            raise _refused(node)


def _field(value: Any, name: str) -> Any:
    """The field `name` of a DTO, a dataclass or a mapping; anything else has none."""
    if isinstance(value, Mapping) and name in value:
        return value[name]
    if isinstance(value, BaseModel) and name in type(value).model_fields:
        return getattr(value, name)
    if dataclasses.is_dataclass(value) and name in {
        one.name for one in dataclasses.fields(value)
    }:
        return getattr(value, name)
    raise exceptions.InvalidMonkeyPatch(f"{type(value).__name__} has no field {name!r}")


@dataclass(frozen=True)
class ParsedExpression:
    """A lambda every node of which is known, and what it computes."""

    parameters: list[str]
    body: ast.expr

    @classmethod
    def parse(cls, source: str) -> "ParsedExpression":
        """The lambda `source` writes, every node of it known; refused, saying which is not."""
        if len(source) > MAXIMUM_LENGTH:
            raise exceptions.InvalidMonkeyPatch(
                f"the expression is longer than {MAXIMUM_LENGTH} characters"
            )
        try:
            written = ast.parse(source.strip(), mode="eval").body
        except (SyntaxError, ValueError, RecursionError) as error:
            raise exceptions.InvalidMonkeyPatch(
                f"the expression is not Python: {error}. To raise, call raise_error(…): Python has no "
                "raise inside a lambda"
            ) from error
        if not isinstance(written, ast.Lambda):
            raise exceptions.InvalidMonkeyPatch(
                "write the expression as a lambda: lambda request: …"
            )
        taken = written.args
        if (
            taken.vararg
            or taken.kwarg
            or taken.defaults
            or taken.kw_defaults
            or taken.posonlyargs
        ):
            raise exceptions.InvalidMonkeyPatch(
                "a lambda names each parameter, with no default"
            )
        parameters = [one.arg for one in taken.args]
        _check(written.body, set(parameters))
        return cls(parameters, written.body)

    def evaluate(
        self,
        arguments: Mapping[str, Any],
        functions: Mapping[str, Callable[..., Any]],
    ) -> Any:
        """What the lambda answers for `arguments`; `functions` are those the patch gives it."""
        callable_functions = {**PLAIN_FUNCTIONS, **functions}

        def computed(node: ast.expr) -> Any:
            match node:
                case ast.Constant():
                    return node.value
                case ast.Name():
                    return arguments[node.id]
                case ast.Attribute():
                    return _field(computed(node.value), node.attr)
                case ast.Subscript():
                    index = node.slice
                    if isinstance(index, ast.Slice):
                        raise _refused(index)
                    held = computed(node.value)
                    if not isinstance(held, (Mapping, list, tuple, str)):
                        raise _refused(node)
                    return held[computed(index)]
                case ast.Call(func=ast.Name() as called):
                    return callable_functions[called.id](
                        *[computed(one) for one in node.args]
                    )
                case ast.Dict():
                    return {
                        computed(key): computed(value)
                        for key, value in zip(node.keys, node.values, strict=True)
                        if key is not None
                    }
                case ast.List():
                    return [computed(one) for one in node.elts]
                case ast.Tuple():
                    return tuple(computed(one) for one in node.elts)
                case ast.BoolOp():
                    stops_at = isinstance(node.op, ast.Or)
                    answered: Any = None
                    for one in node.values:
                        answered = computed(one)
                        if bool(answered) is stops_at:
                            break
                    return answered
                case ast.UnaryOp():
                    return OPERATIONS[type(node.op)](computed(node.operand))
                case ast.BinOp():
                    left, right = computed(node.left), computed(node.right)
                    only_numbers = isinstance(left, NUMBERS) and isinstance(right, NUMBERS)
                    if isinstance(node.op, (ast.Mult, ast.Mod)) and not only_numbers:
                        raise exceptions.InvalidMonkeyPatch(
                            "only numbers are multiplied or divided"
                        )
                    return OPERATIONS[type(node.op)](left, right)
                case ast.Compare():
                    left = computed(node.left)
                    for operation, compared in zip(node.ops, node.comparators, strict=True):
                        right = computed(compared)
                        if not OPERATIONS[type(operation)](left, right):
                            return False
                        left = right
                    return True
                case ast.IfExp():
                    return computed(node.body if computed(node.test) else node.orelse)
                case ast.JoinedStr():
                    return "".join(str(computed(one)) for one in node.values)
                case ast.FormattedValue():
                    return CONVERSIONS[node.conversion](computed(node.value))
                case _:
                    raise _refused(node)

        return computed(self.body)
