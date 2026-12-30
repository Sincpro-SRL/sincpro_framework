# Stream changes to clients

A change notice tells an authorized client that a previously read view may be stale. The client uses the topic from its read, listens for notices and refetches via the normal operation. Authorization applies both when opening the topic and when reading again.

## Why ask the client to reread?

Two changes can arrive while a client is disconnected. Replaying UI edits from partial notifications could leave the screen inconsistent with the server. A change notice can prompt an authorized read of the current view, letting the repository and access policy compute what the client may see now.

Configure a shared notice store and the appropriate wake-up channel for a replicated host. A notice is a refresh signal. A client recovering after disconnection still needs the current read model.

A client names every topic of its screen on one stream: the bell, the record open, each row of a
table. Opening a stream runs the read of each topic once, as the caller. A service open to the
internet can say how many one stream may name (`changes_topics_max=50`); by default it takes them
all.

| Option of `FastApiGateway.app()` and `RestGateway` | Default | Effect |
|---|---|---|
| `changes_path` | `"/changes"` | Where the stream is served; `None` serves none |
| `changes_lasting` | five minutes | How long a stream lasts before the client reconnects and is authorized again |
| `changes_topics_max` | `None` | The most topics one stream may name; one that names more is a 422 |

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### A read of your own

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import use_context
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.entrypoints import FastApiGateway, Profile
from sincpro_framework import ReadOnly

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

### The stream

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

### Real time on your deployment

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
