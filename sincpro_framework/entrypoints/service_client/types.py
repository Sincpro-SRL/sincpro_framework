"""The DTOs of a contract as Python source: each JSON Schema an operation takes or answers, and
every definition it reaches, as the class, the enum or the alias it is.

    types = ContractTypes(contract)
    types.written(contract["operations"]["billing.CommandOpenAccount"]["input"], "CommandOpenAccount")
        ->  "CommandOpenAccount"                 the annotation to write
    types.source()
        ->  "class CommandOpenAccount(DataTransferObject):\n    member_name: str\n…"

Context: a field the service gives a default to is optional here, and says the default when it is a
plain value; the client sends only what was set, so the service's own default always wins. A field
an answer always carries says its default too, so a test writes the answer it simulates with what
matters to it. The grammar of a criteria is the framework's, imported and never written again.
"""

import json
import keyword
from collections.abc import Mapping
from typing import Any

from sincpro_framework.entrypoints.service_client import exceptions
from sincpro_framework.entrypoints.service_client.names import (
    Claimed,
    class_name,
    member_name,
)
from sincpro_framework.sincpro_abstractions import DataTransferObject

IMPORTED = {"Criteria": "from sincpro_framework.ddd.criteria import Criteria"}
"""The definitions the framework already types, by their name in every contract."""

TEXT_FORMATS = {
    "date-time": "datetime.datetime",
    "date": "datetime.date",
    "time": "datetime.time",
    "duration": "datetime.timedelta",
    "uuid": "uuid.UUID",
}
"""What a text of each format is in Python; any other is a `str`."""

DECIMAL_PATTERN = "^(?!^[-+.]*$)"
"""How the pattern of a decimal's text starts, as pydantic writes it."""

PLAIN = {"string": "str", "integer": "int", "number": "float", "boolean": "bool"}

RESERVED = (
    "Any",
    "Literal",
    "StrEnum",
    "ConfigDict",
    "Field",
    "Mapping",
    "Decimal",
    "DataTransferObject",
    "ServiceClient",
    "self",
    "Criteria",
    "datetime",
    "uuid",
)
"""The names a generated module uses itself: what it imports, and the receiver of its methods."""


def is_decimal(schema: Mapping[str, Any]) -> bool:
    """A text that is a decimal: `{"type": "string", "format": "decimal"}`, or the pattern pydantic
    gives one."""
    return schema.get("format") == "decimal" or str(schema.get("pattern", "")).startswith(
        DECIMAL_PATTERN
    )


def docstring(text: str, indent: str) -> list[str]:
    """`text` as a docstring's lines — nothing when there is none."""
    if not text.strip():
        return []
    lines = [line.rstrip() for line in text.strip().splitlines()]
    escaped = [line.replace("\\", "\\\\").replace('"""', '\\"\\"\\"') for line in lines]
    if escaped[-1].endswith('"'):
        escaped[-1] = f'{escaped[-1][:-1]}\\"'
    body = [f'{indent}"""{escaped[0]}', *(f"{indent}{line}".rstrip() for line in escaped[1:])]
    body[-1] = f'{body[-1]}"""'
    return body


class ContractTypes:
    """Every type a client of one contract needs, each written once."""

    def __init__(self, contract: Mapping[str, Any]) -> None:
        self.definitions: dict[str, Mapping[str, Any]] = {
            **{f"#/$defs/{name}": one for name, one in contract.get("$defs", {}).items()},
            **{f"#/models/{name}": one for name, one in contract.get("models", {}).items()},
        }
        self.names: Claimed = Claimed(*RESERVED)
        self.imports: set[str] = set()
        self._of_reference: dict[str, str] = {}
        self._of_schema: dict[str, str] = {}
        self._enums: dict[str, list[str]] = {}
        self._aliases: dict[str, list[str]] = {}
        self._classes: dict[str, list[str]] = {}
        self._members: dict[str, dict[str, str]] = {}
        self._parameters: dict[str, list[tuple[str, str, str]]] = {}

    def reserve(self, name: str) -> None:
        """Keep `name` for the DTO of an operation, before any definition asks for it."""
        self.names.claim(name)

    def _enum(self, name: str, schema: Mapping[str, Any]) -> None:
        members, taken = {}, Claimed("name", "value")
        for value in schema["enum"]:
            members[value] = taken.claim(member_name(value))
        self._members[name] = members
        self._enums[name] = [
            f"class {name}(StrEnum):",
            *docstring(schema.get("description", ""), "    "),
            *(f"    {member} = {value!r}" for value, member in members.items()),
        ]

    def _union(self, options: list[Mapping[str, Any]], hint: str) -> str:
        """Every option once, `None` last; a decimal sent as a number or a text is a
        `Decimal`."""
        if any(is_decimal(one) for one in options):
            options = [one for one in options if one.get("type") not in ("number", "integer")]
        written = list(dict.fromkeys(self.written(one, hint) for one in options))
        if "Any" in written:
            return "Any"
        return " | ".join(
            [one for one in written if one != "None"]
            + (["None"] if "None" in written else [])
        )

    def _reference(self, reference: str) -> str:
        """The name of a definition, written the first time it is asked for: its name is taken
        before its fields are read, so one that holds itself names itself."""
        if reference in self._of_reference:
            return self._of_reference[reference]
        schema = self.definitions.get(reference)
        if schema is None:
            raise exceptions.ProgrammingError(
                f"the contract refers to {reference} and does not define it"
            )
        local = reference.rsplit("/", 1)[-1]
        if local in IMPORTED:
            self.imports.add(IMPORTED[local])
            self._of_reference[reference] = local
            return local
        name = self.names.claim(class_name(local))
        self._of_reference[reference] = name
        self._define(name, schema)
        return name

    def _define(self, name: str, schema: Mapping[str, Any]) -> None:
        """`schema` as what it is: an enum of texts, a class, or an alias of another type."""
        if "enum" in schema and all(isinstance(one, str) for one in schema["enum"]):
            self._enum(name, schema)
        elif "properties" in schema:
            self._class(name, schema)
        else:
            alias = self.written({key: schema[key] for key in schema if key != "title"}, name)
            self._aliases[name] = [f"type {name} = {alias}"]

    def _default(self, schema: Mapping[str, Any], annotation: str) -> str:
        """What a field that may be left out says: its default when it is a plain value, else
        `None`."""
        default = schema.get("default")
        if default is None:
            return "None"
        if isinstance(default, str) and default in self._members.get(annotation, {}):
            return f"{annotation}.{self._members[annotation][default]}"
        parts = annotation.split(" | ")
        if type(default).__name__ in parts or annotation.startswith("Literal["):
            return repr(default)
        return "None"

    def _class(self, name: str, schema: Mapping[str, Any]) -> None:
        self._classes[name] = []
        # A constant tells which class of a union this is: never left out, or it would not travel.
        required = {
            *schema.get("required", ()),
            *(wire for wire, one in schema["properties"].items() if "const" in one),
        }
        fields, renamed, taken = [], False, Claimed()
        parameters: list[tuple[str, str, str]] = []
        for wire, one in schema["properties"].items():
            annotation = self.written(one, f"{name}{class_name(wire)}")
            field = "".join(letter if letter.isalnum() else "_" for letter in wire).lstrip(
                "_"
            )
            if not field or field[0].isdigit():
                field = f"field_{field}".rstrip("_")
            if (
                keyword.iskeyword(field)
                or field in RESERVED
                or hasattr(DataTransferObject, field)
            ):
                field = f"{field}_"
            field = taken.claim(field)
            optional = wire not in required
            default = self._default(one, annotation)
            if not optional and ("const" in one or default == "None"):
                default = ""
            if default == "None" and annotation not in ("Any", "None"):
                annotation = (
                    annotation if annotation.endswith("| None") else f"{annotation} | None"
                )
            parameters.append((field, annotation, default))
            if field != wire:
                renamed = True
                said = f"default={default}, " if default else ""
                default = f"Field({said}alias={json.dumps(wire)})"
            fields.append(f"    {field}: {annotation}" + (f" = {default}" if default else ""))
        self._parameters[name] = parameters
        about = docstring(schema.get("description", ""), "    ")
        body = [*about, *([""] if about and fields else [])]
        if renamed:
            body += ["    model_config = ConfigDict(populate_by_name=True)", ""]
        self._classes[name] = [
            f"class {name}(DataTransferObject):",
            *(body + fields or ["    pass"]),
        ]

    def written(self, schema: Mapping[str, Any] | None, hint: str) -> str:
        """The annotation of `schema`; an object written where it is used becomes a class named
        by its title, else by `hint` — the contract's own definition, when it is one written again.

            written({"type": "array", "items": {"$ref": "#/$defs/Line"}}, "…")   ->  "list[Line]"
            written({"anyOf": [{"type": "string"}, {"type": "null"}]}, "…")      ->  "str | None"
            written({"type": "string", "format": "date"}, "…")                   ->  "datetime.date"
            written(None, "…")                                                   ->  "None"
        """
        if schema is None:
            return "None"
        if "$ref" in schema:
            return self._reference(schema["$ref"])
        if "const" in schema:
            return f"Literal[{schema['const']!r}]"
        if "enum" in schema:
            return f"Literal[{', '.join(repr(one) for one in schema['enum'])}]"
        options = schema.get("anyOf") or schema.get("oneOf") or schema.get("allOf")
        if options:
            return self._union(options, hint)
        kind = schema.get("type")
        if isinstance(kind, list):
            return self._union([{**schema, "type": one} for one in kind], hint)
        if kind == "null":
            return "None"
        if kind == "array":
            if "prefixItems" in schema:
                items = [self.written(one, hint) for one in schema["prefixItems"]]
                return f"tuple[{', '.join(items)}]"
            return f"list[{self.written(schema.get('items', {}), f'{hint}Item')}]"
        if kind == "object" or "properties" in schema:
            return self._object(schema, hint)
        if kind == "string":
            if is_decimal(schema):
                return "Decimal"
            return TEXT_FORMATS.get(schema.get("format", ""), "str")
        return PLAIN.get(str(kind), "Any")

    def _object(self, schema: Mapping[str, Any], hint: str) -> str:
        if "properties" not in schema:
            values = schema.get("additionalProperties")
            value = (
                self.written(values, f"{hint}Value") if isinstance(values, dict) else "Any"
            )
            return f"dict[str, {value}]"
        titled = f"#/$defs/{schema.get('title')}"
        if self.definitions.get(titled) == schema:
            return self._reference(titled)
        same = json.dumps(schema, sort_keys=True)
        if same not in self._of_schema:
            name = self.names.claim(class_name(schema.get("title") or hint))
            self._of_schema[same] = name
            self._class(name, schema)
        return self._of_schema[same]

    def command(self, name: str, schema: Mapping[str, Any]) -> str:
        """The class of an operation's input, under the name it reserved."""
        self._class(name, {"properties": {}, **schema})
        return name

    def parameters(self, name: str) -> list[tuple[str, str, str]]:
        """The fields of a class already written, as the parameters of a function: name, type and
        default — empty for a required one —, the required ones first."""
        return sorted(self._parameters[name], key=lambda one: one[2] != "")

    def forget(self, name: str) -> list[str]:
        """Take the class `name` out of the module, for who writes it its own way: its lines."""
        return self._classes.pop(name)

    def fields(self, name: str) -> list[str]:
        """The fields of a class already written, in the order its schema lists them."""
        return [field for field, _, _ in self._parameters[name]]

    def source(self) -> list[str]:
        """Every type, each group in its order — the enums first, since a default names one —
        and by name, so one contract always writes the same bytes."""
        blocks: list[str] = []
        for group in (self._enums, self._classes, self._aliases):
            for name in sorted(group):
                blocks += [*group[name], "", ""]
        return blocks
