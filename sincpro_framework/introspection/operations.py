"""What a bus can execute, with the schema of each input and response — read off the live bus, so
a workflow is checked against what really runs, and an agent writes one against what really
exists.

    operations = operations_of(billing)
    quote = operations["CommandQuote"]
    quote.required_input    ->  {"amount"}
    quote.response_fields   ->  {"total", "currency"}
    quote.to_json()         ->  {"description": "...", "input": {...}, "response": {...}}
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.ddd.reads.reads import named_in_type
from sincpro_framework.interactions import Interaction
from sincpro_framework.introspection.entity_tags import Role, role_of
from sincpro_framework.introspection.inspector import app_services, features
from sincpro_framework.introspection.schemas import schema_of


@dataclass(frozen=True)
class OperationDescription:
    """One Command the bus executes: its name, its input model, what it answers, and the
    description its handler gives."""

    name: str
    input: type[BaseModel]
    response: Any
    """The declared response: a model, `NoneType` for one that answers nothing, or `None` when
    it is not declared."""

    description: str
    entities: tuple[type, ...] = ()
    """The entities it concerns (`entity_tags`) — a category to group it by."""
    interaction: str | None = None
    """The Interaction class this operation is a step of — none for every other use case."""
    member: str | None = None
    """The method name inside that class, which the generated client keeps."""

    @property
    def role(self) -> Role | StrEnum:
        """What it is for its entity — `get`, `search`, `edit`, …, a role a module declares, or
        `command` —, read off its Command's type (`role_of`)."""
        return role_of(self.input)

    @property
    def answer(self) -> Any:
        """What it answers: the response `execute` declares, else the one its Command names in
        its type — a read `EntityReads` answers declares none, `Get[Issue, ResponseIssue]`
        says it.

            OperationDescription(input=QueryGetIssue, response=None, …).answer  ->  ResponseIssue
            OperationDescription(input=CommandClose, response=None, …).answer   ->  None
        """
        if self.response is not None:
            return self.response
        named = named_in_type(self.input)
        return named[1] if named is not None else None

    @property
    def response_fields(self) -> set[str] | None:
        """The fields a later step may reference; `None` when the response is not declared, so
        they cannot be checked.

            OperationDescription(response=ResponseInvoice, …).response_fields  ->  {"id", "total", …}
            OperationDescription(response=NoneType, …).response_fields         ->  set()  # no answer
            OperationDescription(response=None, …).response_fields             ->  None   # undeclared
            OperationDescription(response=dict[str, int], …).response_fields   ->  None   # no model

        Only a Pydantic model has fields to name; any other declared type is as unknown.
        """
        if self.response is type(None):
            return set()
        if isinstance(self.response, type) and issubclass(self.response, BaseModel):
            return set(self.response.model_fields)
        return None

    @property
    def required_input(self) -> set[str]:
        """The input fields with no default — what a workflow step must fill."""
        return {
            name for name, field in self.input.model_fields.items() if field.is_required()
        }

    def to_json(self) -> dict[str, Any]:
        """The operation as JSON Schema, for an agent or a UI — `response` is `None` unless it
        is a Pydantic model; `entities` by name, `role` as its word."""
        is_model = isinstance(self.response, type) and issubclass(self.response, BaseModel)
        return {
            "description": self.description,
            "entities": [one.__name__ for one in self.entities],
            "role": str(self.role),
            "input": schema_of(self.input),
            "response": schema_of(self.response) if is_model else None,
        }


def operations_of(bounded_context: BoundedContext) -> dict[str, OperationDescription]:
    """Every operation of the bus — built now if it was not yet; a reference is described from
    its registrations."""
    bounded_context.build_root_bus()
    described = {**features(bounded_context), **app_services(bounded_context)}
    return {
        name: OperationDescription(
            name,
            metadata.dto,
            metadata.response,
            metadata.description,
            metadata.entities,
            *(
                (metadata.type.__name__, metadata.type.declaration.steps[metadata.dto].member)
                if issubclass(metadata.type, Interaction)
                else (None, None)
            ),
        )
        for name, metadata in sorted(described.items())
    }
