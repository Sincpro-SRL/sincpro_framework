# PRD_37: Messages on a record

- **Status**: the API is built, in `sincpro_framework.conversations`. Mail, `awaiting_reply`,
  the screen and share links are not.
- **Builds on**: the record's history (`DomainEvents`, the context's `event_table`). The draft
  in #401 asked for the same chatter and also for the screen, `awaiting_reply` and share links
  (PRD 38). This build takes the chatter. Notes are a column, not a filter after the read.
  Share links stay on that draft.
- **Asked by**: customer_cauor — an order, an enrollment and a payment each need the words people
  write on the record. A context can hold millions of facts. A conversation is one record's page
  of them, not a chat across the process.

## What a caller does

```python
@dataclass(kw_only=True)
class OrderMessage(Message, ShopEvent):
    name = "shop.order.v1.message"
    body_max = 5_000          # optional; the framework's cap is 100_000 per text


@dataclass
class Order(ChatterMixin, Entity):
    messages = OrderMessage


class ResponseOrderMessage(DataTransferObject):
    message: OrderMessage


class CommandPostOrder(PostMessage[Order, ResponseOrderMessage]):
    pass


class QueryOrderConversation(Conversation[Order, ResponseOrderEvents]):
    pass


@shop.feature([CommandPostOrder, QueryOrderConversation, QueryGetOrderMessage])
class OrderChatter(Chatter[Order]):
    def include_notes(self, dto: Any) -> bool:
        return self.caller_is_staff()    # optional; the default is dto.notes

    def compose(self, message, dto):
        message.author_name = self.who() # optional; the event keeps what the project sets

    def channel(self):
        return EventLog(self.reads_from())  # optional; the default. An adapter wraps it.
```

`Chatter` lives in `sincpro_framework.conversations`, not on `EntityReads`. A feature that
does not inherit it has no conversation. The bus does not load the module until a project
imports it.

`channel` is the port: `save`, `search`, `get`. `EventLog` is the context's event table. A
project that also speaks to Slack or Discord implements the same three operations. This
package does not.

`CommandPostOrder(id=order.id, body="I paid")` stores an `OrderMessage` and does not move the
record's version. `html` and `markdown` are optional and stored as sent. A file alone is a
message too. Nothing here renders text or moves bytes.

```python
CommandPostOrder(id=order.id, media=[
    MessageMedia(kind=MessageMedia.IMAGE, file=photo),    # renditions stay on the StoredFile
    MessageMedia(kind=MessageMedia.AUDIO, file=voice),
    MessageMedia(kind=MessageMedia.VIDEO, file=clip),
    MessageMedia(kind="plan", file=drawing),              # a kind the project adds
])
```

`kind` is what a screen projects the file as. `image`, `audio`, `video` and `file` are the words
the framework names. Any other word is kept, so a screen grows a kind without a new field and
without a new table. The bytes stay in object storage. The row keeps the `StoredFile`: its key,
its name, its type, its size, and a picture's renditions. A screen that does not know a kind
shows the file.

`QueryOrderConversation(id=order.id)` is that record's public messages, oldest first, fifty at
a time unless the criteria names a page. A caller's criteria is added to the record's scope:
it can ask `actor`, `created_at`, `id` or `internal`, and it cannot drop the record. A file
and a link are not columns, so a criteria does not filter them. `notes=True` includes notes.
A project that decides who may read notes overrides `include_notes` and ignores the flag.

`QueryGetOrderMessage(id=message.id)` reads that one message. `id` is the message's. A note
the read does not include is the same miss as a message that is not there.

`links=["billing.Invoice:0193…"]` points at other records. The record in `id` is the one the
message is posted on, and it is not repeated as a link.

`QueryOrderEvents` is the history. A message is one of its events, notes included: the
conversation is the filtered door.

## How it is stored

The message is a row of the context's event table, under the record's `entity_type` and
`entity_id`. `internal` is a column (`true` a note, `false` a public message, empty for any
other fact), so the page filters it instead of dropping rows after the read. The index of that
page is the one the history already has, `(entity_type, entity_id, id)`.

An entity without `messages` has no conversation. One entity names one message event.

## Not in this PRD's build

- Mail, WhatsApp, or any push. The text is stored; a channel is a later reader of it.
- Playing the audio or the video, or making a rendition. A picture's renditions are the ones
  `StoredFile` already carries from `put_image`.
- `awaiting_reply` on a list of records.
- The screen (`useConversation`, `RecordConversation`). The contract says `conversation` and
  `post_message`, and a message event says `message: true`.
