# Introspection

A bounded context can say what it is: which operations it runs, what each one takes and answers,
which entity it belongs to and what wraps it. A gateway publishes from that answer, a generated
client is written from it, and a screen knows which buttons go next to a record. This page is about
what a project adds to it — the entities a use case concerns — and how it reads the rest.

## The problem

A ticketing service has forty use cases. The screen of one issue should offer the ones about issues:
move it to another project, close it, assign it. If the screen carries that list by hand, the next
use case is written, tested and published, and nobody sees it on the screen. The same list is
written again for the tags of the OpenAPI document and again for the agent that should only be given
the tools of an issue.

What is missing is one fact, said once and where the use case is: this command is about an issue,
and about a project.

## The engineering concept

Software that describes itself to whoever builds on it is
[metadata](https://martinfowler.com/eaaCatalog/metadataMapping.html) read by a generic component
instead of code written for each case: a mapper reads which column a field is stored in, and a
gateway reads which operations a context runs. The document a gateway publishes from it is
[OpenAPI](https://spec.openapis.org/oas/v3.1.0).

## How the industry solves it, and the alternatives

| Approach | What it gives | What it costs |
|---|---|---|
| Django's `_meta` and its admin | Screens from the model's own declarations | It knows the models and not the operations: an action of the business is added to each screen by hand |
| GraphQL introspection | A client asks the server for its whole schema | The schema is a second description, kept beside the code it calls |
| Tags written on each route (FastAPI, Spring) | A document grouped as somebody wrote it | Texts: a renamed entity leaves its old tag behind, and each wire repeats them |
| Sincpro | The registered use cases are the description, for every wire | An operation that names no entity in its type or in its fields has to be tagged once |

## How Sincpro does it, and why

**The bus is the description.** What is read is what was registered, never a copy: the operation
that answers a command, the interceptors around it, the handler it replaced. An operation that is
registered while the process runs is there the next time somebody asks.

**Most operations say their entity already.** Each of the framework's own operations names it in its
type — `Get[Issue, ResponseIssue]`, `Edit[Issue, ResponseEditIssue]` —, and so does a field that is
the key of one, `project: EntityID[Project]`. `@entity_tags(Issue)` is for the rest: a command whose
fields are only texts and numbers. It takes the class, so a rename reaches it and a typo fails when
the module is imported.

**A tag is a description, nothing more.** Nothing runs, is routed, is guarded or is refused because
of it. A use case with no entity belongs to its bounded context alone.

**What an operation is for its entity is read, never declared.** `role_of` looks at what the DTO
descends from: the list is a `search`, the record a `get`, the form an `edit`, the button that
removes it a `delete`, and any other operation a `command`.

```mermaid
flowchart LR
    Case["Registered use case"] --> Operations["operations_of(billing)"]
    Tag["@entity_tags · Get[Issue, …] · EntityID[Project]"] --> Operations
    Operations --> Metamodel["metamodel_of(billing)"]
    Metamodel --> Wires["Gateways: OpenAPI, OpenRPC, MCP tools"]
    Metamodel --> Client["Generated clients"]
    Metamodel --> Screen["Screens: a record and its buttons"]
```

## Executable example

An issue is read by the framework's own operation, and moved by a command of the project.

```python
from dataclasses import dataclass

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, EntityID, EntityReads, Get, ResponseRecord
from sincpro_framework.introspection import (
    Role,
    describe,
    entity_tags,
    metamodel_of,
    operations_of,
    role_of,
)


@dataclass
class Project(Entity):
    name: str = ""


@dataclass
class Issue(Entity):
    title: str = ""


class ResponseIssue(ResponseRecord):
    issue: Issue


class QueryGetIssue(Get[Issue, ResponseIssue]):
    pass


class CommandMoveIssue(DataTransferObject):
    """Move an issue to another project."""

    number: int
    project: EntityID[Project]


class ResponseMoved(DataTransferObject):
    moved: bool


tickets = BoundedContext("tickets", log_after_execution=False)
tickets.add_dependency("repository", MemoryRepository())
tickets.feature(QueryGetIssue)(EntityReads[Issue])


@tickets.feature(CommandMoveIssue)
@entity_tags(Issue)
class MoveIssue(Feature):
    def execute(self, dto: CommandMoveIssue) -> ResponseMoved:
        return ResponseMoved(moved=True)
```

The read says its entity in its type. The command was tagged with the issue, and the project is in
one of its fields.

```python
operations = operations_of(tickets)

assert operations["QueryGetIssue"].entities == (Issue,)
assert operations["QueryGetIssue"].role is Role.GET

moving = operations["CommandMoveIssue"]
assert moving.entities == (Issue, Project)
assert moving.role is Role.COMMAND
assert moving.required_input == {"number", "project"}
assert moving.response_fields == {"moved"}
```

`describe` says who answers one command and what is around it.

```python
@tickets.interceptor(CommandMoveIssue)
def only_open_issues(dto, call_next):
    return call_next(dto)


answering = describe(tickets, CommandMoveIssue)
assert answering.type is MoveIssue
assert answering.interceptors[0].endswith("only_open_issues")
```

`metamodel_of` is all of it as data: the models, the operations and the types they share. It is what
[the contract of a client](../entrypoints/contracts.md) is made of.

```python
written = metamodel_of(tickets)

assert written["bounded_context"] == "tickets"
assert set(written["models"]) == {"Issue", "Project"}
assert written["operations"]["tickets.CommandMoveIssue"]["role"] == "command"
assert role_of(CommandMoveIssue) is Role.COMMAND
```

## Reference

Everything is in `sincpro_framework.introspection`.

| Name | What it does |
|---|---|
| `@entity_tags(Issue, Project)` | Says which entities a Feature, an ApplicationService or a Command concerns. Each one is a class; naming none is a `ProgrammingError` |
| `operations_of(billing)` | Every operation by the name of its DTO, as an `OperationDescription`: `input`, `answer`, `required_input`, `response_fields`, `entities`, `role`, `description`, `to_json()` |
| `role_of(dto)` | What the operation is for its entity: a `Role`, or the one a module's DTO declares in `entity_role` |
| `Role` | `GET`, `GET_MANY`, `LITERAL_SEARCH`, `SEARCH`, `EVENTS`, `PREVIEW`, `EDIT`, `DELETE`, `ARCHIVE`, `RESTORE`, `PURGE`, `EXPORT`, `COMMAND` |
| `features(billing)`, `app_services(billing)` | The registered handlers by the name of their DTO, as `FeatureOrAppServiceMetadata`: `type`, `instance`, `response`, `interceptors`, `replaces`, `entities` |
| `describe(billing, Command)` | The same, for the one command; `KeyError` when nothing answers it |
| `dtos(billing)` | The DTOs that are registered, as `DtoMetadata`: `type` and `description` |
| `metamodel_of(billing, events=False)` | The context as JSON: `models`, `operations`, `$defs`, its `interactions` and, when asked, its `events`; `version` is the fingerprint of all of it |
| `export_metamodel(billing, path)` | Writes it to a file, the same bytes for the same code, and answers its version |

`operations_of` and `metamodel_of` build the bus when it was not built yet. `features`,
`app_services`, `dtos` and `describe` read one that is, and raise `ValueError` for one that never was.
A context that another service hosts is described from what was registered, and never built.

## What it does not do

- It publishes nothing: which operations are exposed, and on which wire, is
  [the gateway's](../entrypoints/README.md).
- It says who may call an operation nowhere: that is
  [the access control's](../application_components/identity/README.md).
- What the use cases read, write and tell each other is not here: that is
  [the architecture map](../application_components/architecture-map.md).

[Entity tags](../../sincpro_framework/introspection/entity_tags.py) ·
[Operations](../../sincpro_framework/introspection/operations.py) ·
[Metamodel](../../sincpro_framework/introspection/metamodel.py) ·
[Tests](../../tests/introspection/)
