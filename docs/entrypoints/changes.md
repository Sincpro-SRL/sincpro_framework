# A stream of changes: the application tells, the wire carries, the client reads again

A screen shows a snapshot it read over REST — an interaction's envelope, a record's timeline, the
bell's inbox. When it changes, the screen reads again, through the same operation. A stream only
tells it **when**: one `ChangeNotice` per change, a topic and a position, never the data.

```
the application                          the wire                         the client
──────────────────────────────           ─────────────────────────        ─────────────────────
a write stored                           GET /changes?topic=…&topic=…     reads: envelope / page
  → use_context().notices()                each topic opened by its         holds its position
      .notify(topic, position)               read, as the caller          hears a notice
  saved where the context is saved       then each notice, as SSE         position ≠ held → reads
  (memory · Redis · a SQL table)         for five minutes; reconnects       again, as always
```

Every write stays where it was; nothing about the data travels on the stream. Who may hear a topic
is who may read it: the wire opens a topic by calling the read that answers it, with the caller's
credentials and context, and a read that answers another topic — or refuses — closes the door.

Every block on this page runs, in order, in `tests/docs/test_persistence_guide.py`.

## What tells, out of the box

| The read | Its topic | Told when | Position |
|---|---|---|---|
| an interaction's `read` (and every answer of it) | `interaction:<context>.<Class>:<owner mark>:<id>` — the mark a digest of the owner, so two tenants sharing an id never hear each other | each version stored, and when it is dropped | the version (`""` once dropped) |
| a record's `Timeline` | `conversation:<context>.<Entity>:<id>` | each message write, once committed — by the conversation itself | a new id |
| the caller's `Inbox` | `inbox:<context>:<user>` | each notification `ConversationEvents` makes | the notification's id |

Each answer says its topic — the envelope's `topic`, `ResponseTimeline.topic` and `.position`,
`ResponseInbox.topic` and `.position` —, so a client never builds one. The client contract
publishes, per operation, the topic it answers (`notice_topic`), and OpenAPI lists them under
`x-sincpro-topics` on `GET /changes`.

## A read of your own

Any read DTO opens a topic when it says which (`notice_topic`), and answers it; the write tells it
once stored:

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import InMemoryContexts, use_context
from sincpro_framework.entrypoints import FastApiGateway, Profile
from sincpro_framework.sincpro_abstractions import ReadOnly

billing = UseFramework("billing", log_after_execution=False)
billing.store_context_in(InMemoryContexts())
BALANCES: dict[str, int] = {}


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
class Balance(Feature):
    def execute(self, dto: QueryBalance) -> ResponseBalance:
        topic = QueryBalance.notice_topic("billing", dto.id)
        position = use_context().notices().positions([topic])[0].position
        return ResponseBalance(amount=BALANCES.get(dto.id, 0), topic=topic, position=position)


@billing.feature(CommandCharge)
class Charge(Feature):
    def execute(self, dto: CommandCharge) -> None:
        BALANCES[dto.id] = BALANCES.get(dto.id, 0) + dto.amount
        topic = QueryBalance.notice_topic("billing", dto.id)
        use_context().notices().notify(topic, str(BALANCES[dto.id]))
```

The position is read before the data, so a change that lands in between is told again. A write in
a unit of work tells once it committed (`repository.after_commit`); a store's write — an
interaction's — tells right after it stored.

## The stream

`FastApiGateway.app()` and `RestGateway` serve it at `/changes` (`changes_path=`, `None` to serve
none) — on a product's host, `/api/changes` beside the other doors ([hosting.md](hosting.md)) —,
as soon as one published read answers a topic:

```python
from datetime import timedelta

app = FastApiGateway({"billing": billing}, profile=Profile.RPC).app(
    changes_lasting=timedelta(milliseconds=100)
)
http = TestClient(app)

BALANCES["C-1"] = 0
read = billing(QueryBalance(id="C-1"))
billing(CommandCharge(id="C-1", amount=10))
with http.stream("GET", "/changes", params={"topic": read.topic}) as stream:
    told = [line for line in stream.iter_lines() if line.startswith("data: ")]

assert told == ['data: {"topic": "balance:billing:C-1", "position": "10"}']
assert http.get("/changes", params={"topic": "balance:nowhere:1"}).status_code == 404
```

| What | How |
|---|---|
| a topic | `?topic=…`, repeated — fifty at most: one screen and its panels on one line |
| opening it | the read whose `notice_topic` starts it, called as the caller: its `id` is the topic's last part — an `Inbox` has none and is the caller's own |
| a refusal | the read's status (401, 403, 404…) before any stream — `EventSource` does not reconnect to it |
| a topic no read answers, or one the caller's read does not | 404 |
| each event | `event: notice`, `data: {"topic", "position"}` — each topic's position first, then each change |
| quiet | a comment every 15 seconds, so a proxy keeps the line |
| how long | `changes_lasting` (five minutes); then `EventSource` reconnects and every topic is opened again — a caller who lost the right to read stops hearing |

On the client: hold the position the read answered; on a notice whose position is another, read
again — the interaction's `read`, the timeline `after` the newest entry shown, the inbox's first
page. On a reconnect, each topic's position is told again: the same position, nothing to do.

```ts
const live = new EventSource(`/changes?topic=${encodeURIComponent(envelope.topic)}`);
live.addEventListener("notice", (event) => {
  const { position } = JSON.parse(event.data);
  if (position !== String(envelope.version)) refresh();   // the same read, as always
});
```

## Real time on your deployment

Two jobs, two places, both named where the context is saved:

- **Where each topic stands** is saved on the context's store (`use_context().notices()`), under
  `SINCPRO_NOTICE:<topic>`, for a day. Every replica reads it: this is the safety net.
- **What wakes the waiting** is a `NoticeChannel` the project names. It only wakes; it holds
  nothing.

```python
from sincpro_framework.context import KeyValueContexts
from sincpro_framework.data_layer.store import InMemoryNoticeChannel, InMemoryKeyValue

# store_context_in(KeyValueContexts(RedisKeyValue(redis)), notice_channel=RedisNoticeChannel(redis))
# billing.store_context_in(own_store, notice_channel=PostgresNoticeChannel(database))
channel = InMemoryNoticeChannel()
billing.store_context_in(KeyValueContexts(InMemoryKeyValue()), notice_channel=channel)
with billing.context({}):
    assert use_context().notices().channel is channel
```

Name it once for the deployment with the process's `store_context_in(store, notice_channel=…)`; a bounded
context that keeps its context in a store of its own names its own beside it
(`billing.store_context_in(own_store, notice_channel=…)`). A context's own wins over the process's.

| Channel | A notice reaches a waiting stream | Costs | Extra |
|---|---|---|---|
| none named: this process's memory | at once in this process; another replica within a second, by reading the positions again (said once in the log) | one read per stream per second | — |
| `RedisNoticeChannel(client)` | at once, every replica | one `PUBLISH` per notice, one subscription per process | `[redis]` |
| `PostgresNoticeChannel(database)` | at once, every replica | one `pg_notify` per notice, one `LISTEN` connection per process | `[sqlalchemy]`, psycopg 3 |

When the channel is down, nothing is lost: the positions are read again every second. A stream
reads its topics' positions in one call per second, whatever their number. A channel of the
project's own (NATS, a broker) is a `NoticeChannel` that passes
`runtime.testing.NoticeChannelContract`.
