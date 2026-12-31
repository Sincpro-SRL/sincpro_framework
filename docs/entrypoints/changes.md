# Stream changes to clients

A screen shows what it read a moment ago, and somebody else has just changed it. The application tells
that something changed, without saying what; the screen that listens reads again, with the same
operation and the rights of whoever is looking. Every REST gateway carries those notices at
`GET /changes`.

## The problem: a screen that is right until somebody else writes

Two people collect at the same desk. One charges a customer, and the other keeps seeing the old balance
until the page is loaded again, so the customer pays twice. Asking every two seconds costs a query per
screen that almost always says nothing changed. Sending the new balance through the socket is worse in
silence: the screen now has a second way to learn it, one that skipped the permissions and lost the two
messages sent while the laptop was asleep.

## The engineering concept

- **Event notification** ([Fowler](https://martinfowler.com/articles/201701-event-driven.html)): the
  message says that something happened, and whoever cares goes back to the source.
- [Server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html): one HTTP answer
  that never ends, which a browser opens with `EventSource` and opens again by itself.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Ask every few seconds | The screen repeats its read | Simple. A query per screen, late by the interval |
| A socket that carries the data (Pusher, Firebase, GraphQL subscriptions) | Each change is sent whole | Immediate. A second path to the data, with permissions of its own, and what was missed while away is lost |
| A socket that carries a notice (the bus of Odoo) | The client is told, and reads | One path to the data. Needs a connection of its own protocol |

## How Sincpro does it, and why

- **A notice has no data.** It is a topic and a position: `balance:billing:C-1` stands at `10`. The
  screen reads again through the operation it already had, so there is one place that decides what each
  person sees.
- **The application tells it, the wire carries it.** `use_context().notices().notify(topic, position)`
  is a line of the use case that wrote. An interaction, a conversation and an inbox tell theirs without
  being asked.
- **Whoever may read it may hear it.** The stream opens each topic by running its read as the caller. A
  read that is refused answers its 401 or 404 and opens nothing, and the client reconnects every five
  minutes, so losing the right to read is losing the stream.
- **Nothing is missed.** Where each topic stands is saved where the context is saved, in Redis or in the
  database, for every replica. A client that comes back is told each position at once and compares it with
  the one it has.
- **A channel only makes it faster.** Redis or Postgres wake the other replicas in milliseconds. Without
  one, or with it down, each replica reads the positions again every second.

```mermaid
sequenceDiagram
    participant Screen
    participant Gateway as Gateway (any replica)
    participant Store as Store of the context
    participant UseCase as Use case (another replica)
    Screen->>Gateway: GET /billing/balances/C-1
    Gateway-->>Screen: amount 0, its topic balance:billing:C-1 and where it stands
    Screen->>Gateway: GET /changes?topic=balance:billing:C-1
    Gateway->>Gateway: the read of that topic, as the caller
    UseCase->>Store: notify("balance:billing:C-1", "10")
    Store-->>Gateway: woken by the channel, or within a second
    Gateway-->>Screen: event: notice, position 10
    Screen->>Gateway: GET /billing/balances/C-1
    Gateway-->>Screen: amount 10
```

## Executable example

### A read that says its topic

The DTO of the read says how its topics are named, and the answer carries the topic and the position it
was read at. The use case that writes tells the new one.

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.context import use_context
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.entrypoints import FastApiGateway, rest

billing = UseFramework("billing", log_after_execution=False)
billing.store_context_in(InMemoryContexts())
BALANCES: dict[str, int] = {"C-1": 0}


class QueryBalance(ReadOnly):
    id: str

    @classmethod
    def notice_topic(cls, bounded_context: str, key: str) -> str:
        return f"balance:{bounded_context}:{key}"


class ResponseBalance(DataTransferObject):
    amount: int
    topic: str
    position: str


class CommandCharge(DataTransferObject):
    id: str
    amount: int


@billing.feature(QueryBalance)
@rest.get("/balances/{id}")
class Balance(Feature):
    def execute(self, dto: QueryBalance) -> ResponseBalance:
        topic = QueryBalance.notice_topic("billing", dto.id)
        [standing] = use_context().notices().positions([topic])       # before the read
        return ResponseBalance(
            amount=BALANCES.get(dto.id, 0), topic=topic, position=standing.position
        )


@billing.feature(CommandCharge)
@rest.post("/balances/{id}/charge")
class Charge(Feature):
    def execute(self, dto: CommandCharge) -> None:
        BALANCES[dto.id] = BALANCES.get(dto.id, 0) + dto.amount
        topic = QueryBalance.notice_topic("billing", dto.id)
        use_context().notices().notify(topic, str(BALANCES[dto.id]))
```

The position is read before the balance: a charge that lands between the two leaves the screen with an
old position, so it reads once more and never once less. Over a database, tell it once the write is
stored: `unit.after_commit(…)` of the [unit of work](../core/persistence/transactions.md).

### The stream

```python
from datetime import timedelta

app = FastApiGateway([billing]).app(changes_lasting=timedelta(milliseconds=100))
http = TestClient(app)

read = http.get("/billing/balances/C-1").json()
assert (read["amount"], read["position"]) == (0, "")
assert http.post("/billing/balances/C-1/charge", json={"amount": 10}).status_code == 204

with http.stream("GET", "/changes", params={"topic": read["topic"]}) as stream:
    told = [line for line in stream.iter_lines() if line.startswith("data: ")]
assert told == ['data: {"topic": "balance:billing:C-1", "position": "10"}']
assert http.get("/billing/balances/C-1").json()["amount"] == 10

assert http.get("/changes", params={"topic": "balance:nowhere:1"}).status_code == 404
```

A browser needs no library:

```js
const changes = new EventSource("/changes?topic=" + encodeURIComponent(read.topic));
changes.addEventListener("notice", (event) => {
  if (JSON.parse(event.data).position !== read.position) readAgain();
});
```

### On your deployment

Name the channel where the context is saved. One replica needs none.

```python
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.notice_channels import InMemoryNoticeChannel

# store_context_in(KeyValueContexts(RedisKeyValue(redis)), notice_channel=RedisNoticeChannel(redis))
# billing.store_context_in(own_store, notice_channel=PostgresNoticeChannel(database))
channel = InMemoryNoticeChannel()
billing.store_context_in(KeyValueContexts(InMemoryKeyValue()), notice_channel=channel)
with billing.context({}):
    assert use_context().notices().channel is channel
```

## Reference

### What a use case says

| Name | What it does |
|---|---|
| `use_context().notices().notify(topic, position)` | The topic stands there now. Any text that changes with each write: a version, the id of the last event |
| `use_context().notices().positions([topic, …])` | Where each one stands, empty for one never told |
| `notice_topic(cls, bounded_context, key)` on the DTO of a read | How its topics are named. It opens the stream of any topic that starts like that |
| `notice_payload(cls, key)` on the same DTO | What it is called with to open one. Without it, `id` is the key |
| `topic` and `position` in the answer of the read | The stream is opened only when the read answers the topic that was asked |

These tell and open their own: the `read` of an [interaction](../application_components/interactions.md),
the timeline of a [conversation](../application_components/conversations.md) and an inbox.

### The stream

| Option of `FastApiGateway.app()` and of `RestGateway` | Default | Effect |
|---|---|---|
| `changes_path` | `"/changes"` | Where it is served, when a published read says its topic. `None` serves none |
| `changes_lasting` | five minutes | How long a stream lasts before the client connects again, and is authorized again |
| `changes_topics_max` | `None` | The most topics one stream may name. One that names more is a 422 |

| The client sends | It is answered |
|---|---|
| `GET /changes?topic=…&topic=…`, every topic of the screen in one | `text/event-stream`: `event: notice`, and `data: {"topic": …, "position": …}` for each one, first where it stands and then each time it moves |
| A topic nobody reads, or one the caller's read does not answer | 404, and no stream |
| No topic | 422 |
| Nothing happens for a while | A comment every 15 seconds, so that no proxy closes it |

### The channel

| `store_context_in(…, notice_channel=)` | For |
|---|---|
| none named | One process. Replicas over a shared store read the positions again every second |
| `RedisNoticeChannel(client, prefix="")` | Every replica on one Redis |
| `PostgresNoticeChannel(database)` | Every replica on one PostgreSQL, with no Redis |
| `InMemoryNoticeChannel()` | A test |
| A `NoticeChannel` of the project's | `announce(topic)` and `listen(heard)`. `NoticeChannelContract` of `sincpro_framework.test_environment.unit` proves it |

## What it does not do

- **It says nothing of what changed.** Two writes between two reads are one notice, and the client reads
  the last. A history is a matter of [domain events](../application_components/events.md).
- **It is one way.** What a client does is a use case, sent as any other.
- **It opens a stream per screen that is open.** Each one holds a connection of the server, so count them
  when sizing it. `EventSource` sends no headers of its own: the caller is known by a cookie, or by a
  provider that reads the query string.
- **It is served over REST.** gRPC, JSON-RPC and MCP have no stream of changes.

[Stream](../../sincpro_framework/entrypoints/infrastructure/changes.py) ·
[Notices](../../sincpro_framework/data_layer/store/entrypoint/notices.py) ·
[Tests](../../tests/context/test_change_notices.py) · [FastAPI](fastapi.md) ·
[Execution context](../core/context.md)
