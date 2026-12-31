# A transport of your own

The framework publishes use cases over REST, JSON-RPC, gRPC, MCP and a queue. A command line, the
webhooks of a provider or a protocol of a machine is one more way in, and a project writes it as a
**wire**: what a use case declares on it, the name each one answers, and what serves them. The
gateway does the rest, the same as for the wires that come with the framework.

## The problem: one more way in, written beside the others

The back office runs a few use cases from a terminal: issue an invoice, close the month. Somebody
writes a script that imports the Features and calls them. The script skips the permissions, because
it never went through the bus. It lists by hand what it runs, so the use case added last month is not
there. And two commands with one name are found out by whoever types it.

## The engineering concept

- **Ports and adapters** ([Cockburn](https://alistair.cockburn.us/hexagonal-architecture/)): the
  application says how it is driven, and each technology is an adapter that drives it.
- **Declared exposure**: a use case says on which wires it is published, next to its code. What a wire
  publishes is read from there, never from a second list.
- **Fail when it is built, not when it is called**: every contradiction of the surface is told at
  once, before anything is served.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A script per command | Imports the code and calls it | Skips permissions, context and traces; each one drifts on its own |
| A framework of commands ([Click](https://click.palletsprojects.com/), [Django commands](https://docs.djangoproject.com/en/stable/howto/custom-management-commands/)) | A function per command | Good at a terminal; the use case is written again as a command |
| A generated client over HTTP | The command calls the service | Right from another machine; needs the service up and a credential |

## How Sincpro does it, and why

- **The wire translates, the gateway decides.** `Gateway` finds what each bus registered, resolves
  what is published (`@internal`, `include` and `exclude`, `override`, the decorator, the group, what
  the wire derives, in that order) and validates it. `Wire` answers four questions of its own.
- **Every call goes through the bus.** What a wire serves is `operation.call`: the context, the
  identity, the permissions, the interceptors and the trace are there without asking for them.
- **Returned, never started.** `build` answers what the project runs, so it is mounted, tested and
  wrapped as any other object.

## Executable example

### What a use case declares on it

A binding is what a use case says of this wire, and the decorator writes it down. A field that is
given wins over what the wire derives, so the decorator gives only what was said.

```python
from collections.abc import Callable, Sequence
from typing import Any, ClassVar

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.context import EntrypointKind
from sincpro_framework.entrypoints import (
    Binding,
    Gateway,
    Group,
    Operation,
    Resolved,
    Wire,
    declare,
)


class CommandLineBinding(Binding):
    """The line of the terminal that runs a use case."""

    wire: ClassVar[str] = "command_line"

    line: str | None = None


def command_line(line: str = "") -> Callable[[type], type]:
    """`@command_line("issue")` on a handler; `@command_line()` leaves the line to be derived."""
    said = CommandLineBinding(line=line) if line else CommandLineBinding()
    return lambda handler: declare(handler, said)


class CommandIssueInvoice(DataTransferObject):
    customer: str
    total: int


class ResponseIssueInvoice(DataTransferObject):
    number: str


class CommandCloseMonth(DataTransferObject):
    month: str


class ResponseCloseMonth(DataTransferObject):
    closed: str


billing = BoundedContext("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
@command_line("issue")
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
        return ResponseIssueInvoice(number=f"F-{dto.customer}-{dto.total}")


@billing.feature(CommandCloseMonth)
@command_line()
class CloseMonth(Feature):
    def execute(self, dto: CommandCloseMonth) -> ResponseCloseMonth:
        return ResponseCloseMonth(closed=dto.month)
```

### The wire

`derive` names what declared no line, `validate` says what this wire refuses, and `build` answers what
serves it: here, a function that runs one line.

```python
class CommandLine(Wire[CommandLineBinding]):
    binding = CommandLineBinding

    def derive(self, operation: Operation, group: Group) -> CommandLineBinding:
        name = operation.command.__name__.removeprefix("Command").lower()
        return CommandLineBinding(line=f"{group.prefix or group.alias} {name}")

    def name_of(self, resolved: Resolved[CommandLineBinding]) -> str:
        return resolved.binding.line or ""

    def validate(self, surface: Sequence[Resolved[CommandLineBinding]]) -> list[str]:
        lines = [self.name_of(one) for one in surface]
        repeated = sorted({one for one in lines if lines.count(one) > 1})
        return [f"command_line: {one!r} runs two use cases" for one in repeated]

    def build(self, surface: Sequence[Resolved[CommandLineBinding]]) -> Callable[..., Any]:
        calls = {self.name_of(one): one.operation.call for one in surface}

        def run(line: str, **values: Any) -> dict[str, Any]:
            return calls[line](values, None, None, EntrypointKind.DIRECT)

        return run


gateway = Gateway([billing], port=CommandLine())
run = gateway.build()

assert run("issue", customer="ana", total=90) == {"number": "F-ana-90"}
assert run("billing closemonth", month="2026-12") == {"closed": "2026-12"}
assert [one.name for one in gateway.manifest()] == ["billing closemonth", "issue"]
```

`call` takes the values, the context a caller carried, its credentials and the kind of entrance. A
wire that hears another machine hands the four: `Credentials.from_headers(...)` lets the
`AccessControl` of the bus say who is calling, and the kind is the closest one — `EntrypointKind.REST`
over HTTP, `QUEUE` for a message.

### What does not hold is refused before it is served

```python
from sincpro_framework import exceptions

clashing = Gateway([billing], port=CommandLine()).override(CommandCloseMonth, line="issue")
assert clashing.verify() == ["command_line: 'issue' runs two use cases"]
try:
    clashing.build()
except exceptions.ProgrammingError as refused:
    assert "runs two use cases" in str(refused)
else:
    raise AssertionError("a surface that does not hold was built")
```

## Reference

| Name | What it answers |
|---|---|
| `Binding` | What a use case declares: a subclass with its `wire` name and its fields. One it does not have is refused |
| `declare(handler, binding)` | Records it: what the decorator of a wire does |
| `Wire.derive(operation, group)` | The binding of a use case that said nothing, or said a part |
| `Wire.derive_declared(operation, group, declared)` | The same, when what is derived depends on what was declared |
| `Wire.name_of(resolved)` | The name the use case has on this wire; the one of its Command by default |
| `Wire.reached_by(resolved)` | How a client reaches it, for a [client contract](contracts.md); its name by default |
| `Wire.validate(surface)` | What this wire refuses, a sentence each |
| `Wire.build(surface)` | What serves it. Returned by `Gateway.build()` |
| `Wire.carries_bytes` | `True` when its payload holds bytes. A DTO with a `bytes` field is left off a wire that does not |
| `Operation` | The facts of a use case: its Command, its schemas, whether it only reads, who may call it, and `call` |
| `Gateway([billing, …], port=wire)` | The surface: `add`, `group`, `override`, `bind`, `verify`, `manifest`, `build` |

## What it does not do

- **It opens no socket and starts no process.** `build` answers an object; the project runs it.
- **It adds nothing to who may call what.** That is the `AccessControl` of each bus.
- **It does not translate a failure.** `problem_of(error)` answers what every wire tells: the kind,
  the reason, the words and the next step, for the wire to write in its own way.

[Entrypoints](README.md) · [Failures](../core/failures.md) · [Contracts](contracts.md) ·
[Tests](../../tests/entrypoints/test_exposure_manifest_and_wire.py)
