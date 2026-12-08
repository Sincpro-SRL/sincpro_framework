# PRD_37: Messages on a record

- **Status**: the API is built. Files, mail, `awaiting_reply` and the screen are not.
- **Builds on**: the record's history (`DomainEvents`, the context's `event_table`), `DeliverableEventMixin`
  (an event opts into a column).
- **Asked by**: customer_cauor — an order, an enrollment and a payment each need the words people
  write on the record. A context can hold millions of facts. A conversation is one record's page
  of them, not a chat across the process.

## What a caller does

```python
@dataclass(kw_only=True)
class OrderMessage(MessageEventMixin, ShopEvent):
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


@shop.feature([CommandPostOrder, QueryOrderConversation])
class OrderDesk(EntityEdits[Order]):
    def include_notes(self, dto: Any) -> bool:
        return self.caller_is_staff()    # optional; the default is dto.notes
```

`CommandPostOrder(id=order.id, body="I paid")` stores an `OrderMessage` and does not move the
record's version. `html` and `markdown` are optional and stored as sent; at least one of the
three texts has to say something. Nothing here renders them.

`QueryOrderConversation(id=order.id)` is that record's public messages, oldest first, fifty at
a time unless the criteria names a page. `notes=True` includes notes. A project that decides
who may read notes overrides `include_notes` and ignores the flag.

`QueryOrderEvents` is the history. A message is one of its events, notes included: the
conversation is the filtered door.

## How it is stored

The message is a row of the context's event table, under the record's `entity_type` and
`entity_id`. `internal` is a column (`true` a note, `false` a public message, empty for any
other fact), so the page filters it instead of dropping rows after the read. The index of that
page is the one the history already has, `(entity_type, entity_id, id)`.

An entity without `messages` has no conversation. One entity names one message event.

## Not in this PRD's build

- A file on the message.
- Mail, WhatsApp, or any push. The text is stored; a channel is a later reader of it.
- `awaiting_reply` on a list of records.
- The screen (`useConversation`, `RecordConversation`). The contract says `conversation` and
  `post_message`, and a message event says `message: true`.
