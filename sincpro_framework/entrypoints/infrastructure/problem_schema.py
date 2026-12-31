"""What a document says a failed call answers: the schema of the `Problem` every wire tells, read off
the class, so what is described is what is answered.

    problem_schema()["properties"]["next_step"]["enum"]    ->  ["fix_request", "authenticate", …]
"""

from typing import Any

from sincpro_framework.introspection.schemas import inlined
from sincpro_framework.problem import Problem


def problem_schema() -> dict[str, Any]:
    """The members of a problem as its body has them (`Problem.body`), its closed sets written in
    place: one definition, that takes no other name of the document it goes in.

        problem_schema()
        ->  {"title": "Problem", "type": "object", "additionalProperties": True,
             "properties": {"kind": {"type": "string", "enum": ["invalid", …], …}, …},
             "required": ["kind", "reason", "title", "status", …]}

    As it is written, not as it is read: `retry_after` is a number of seconds. What an error
    discloses besides (`extensions`) is written beside them, so others are allowed.
    """
    schema = Problem.model_json_schema(mode="serialization")
    described = inlined(schema, schema.pop("$defs"))
    del described["properties"]["extensions"]
    return {**described, "additionalProperties": True}
