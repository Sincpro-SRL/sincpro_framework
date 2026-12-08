# PRD_37: Messages on a record — the conversation beside its history, as Odoo's chatter

- **Status**: proposed. Nothing built.
- **Builds on**: PRD_33 (client contract), the record's history (`DomainEvents`, `history_of`),
  object storage and its uploads (`files_route`, `upload_route`), `DeliverableEventMixin` (how an
  event opts into something).
- **Asked by**: customer_cauor (CAUOR) — an order of the shop, a course's enrollment and a payment
  of dues each need the conversation between the colegiado and the staff: «I already paid», «the
  proof is blurry, send it again», a file attached. Today a record only has its events.

## Problem

A record's history says what the system did — created, approved, rejected —, never what people
said. When a payment is rejected the payer reads one line of reason and cannot answer; when a
proof is missing nobody can ask for it on the record itself; the staff cannot leave a note for
each other. Every project then builds its own comments table, its own screen, its own rules of
who reads what — or the conversation moves to WhatsApp and the record forgets it.

Odoo answers it once for every model (`mail.thread`): the chatter — messages that leave, internal
notes that stay, attachments, followers — beside the record's tracking. web-ui already draws it
(`Activity` with `messages` and a `MessageComposer` that tells a note from a message); what is
missing is the model behind it and the wiring between them.

## The idea — a message is one more event of the record

A message is a fact about a record, said by a person, at a moment, that never changes after: it
is a `DomainEvent`. Stored in the context's event table under the record's `entity_type` and
`entity_id`, it joins the history every screen already reads, with every rule it already has:
who may read the record reads its history (`hides_history`); a field the caller may not read is
left out of what they are told (`told`). No second table, no second reader, no second permission
model.

```python
@dataclass(kw_only=True)
class MensajeDelPedido(MessageEventMixin, TiendaEvent):
    name = "tienda.pedido.v1.mensaje"          # the context's own event, in its own table

@tienda.feature(CommandEscribirEnPedido)
@entity_tags(Pedido)
@rest.post("/pedidos/{id}/mensajes")
class EscribirEnPedido(PostMessage[Pedido, MensajeDelPedido]):
    pass                                        # who may write, the files, the event: the template's
```

### Backend (`sincpro_framework`)

| Piece | What it is |
|---|---|
| `MessageEventMixin` (`ddd.events`) | What an event carries to be a message: `body` (plain text, bounded), `internal` (a note: it stays with the staff), `files` (each a stored object: `key`, `name`, `content_type`, `size`), and `actor` / `created_at` it already has. Marked in the contract (`message: true`) so a client tells it from a fact. |
| `PostMessage[Entity, Event]` (`ddd`, beside `Edit`, `Archive`) | The use case template: `CommandPostMessage(id, body, internal=False, files=[upload ids])`. 1. The record read within the caller's reach (`AggregateNotFound` otherwise) — writing needs reading. 2. A note (`internal`) only for who holds the context's note permission (`notes=` on the template, a `Permission`). 3. Each upload taken once into `messages/<entity>/<id>/…` (the upload's own checks: kind, size, signature). 4. The event recorded on the record and saved with it — its version untouched: a message is not an edit. Final: the message as it was stored. |
| Reading | Unchanged: `DomainEvents` answers messages with the other events. New: an event with `internal=True` is left out for a caller without the note permission — the same place that leaves a field out (`told`), so no screen can show a note by mistake. Each file answered as a signed link (`ObjectStorage.link`), never its key. |
| Contract | The template's command is the entity's `postMessage`; the event lists `message: true`. `export-client-contract` needs nothing else. |

Out of this PRD: editing or deleting a message (a correction is another message — the history is
append-only, as Odoo's audit asks), reactions, mentions, followers.

### Who learns that someone wrote — in the system only

No mail, no push in this PRD (a project without a mail provider still gets the conversation).
What a screen needs is to know **what waits for an answer**:

- `awaiting_reply` — a computed field a project opts into on its entity (`computed(python=…)`
  over its latest message event): the last message is the other side's and nobody answered it.
  The staff's lists filter and count it («Por responder»); the payer's portal counts it on its
  bell.
- The «other side» is the project's rule (`replies=` on the template: which permission answers —
  the staff's), not the framework's guess.

### Web (`@sincpro/web-framework`, `@sincpro/web-ui`)

| Piece | What it is |
|---|---|
| `useHistory` → `useConversation(entity, id)` | The same reading, split: facts as `HistoryEntry`, messages as web-ui's `Message` (`author` by the caller's name lookup, `internal`, `files` as their signed links). Asked again after a post (`follows`). |
| `RecordScreen.Activity` | When the entity declares `postMessage`, it draws web-ui's `Activity` with `messages` and a `MessageComposer`: «Mensaje» always, «Nota interna» when the caller may write notes. No screen writes it by hand. |
| `RecordConversation` | The same conversation outside a `RecordScreen` — a portal's own page (an order of the shop, a payment): `<RecordConversation entity={pedidos} id={id} />`. |
| `MessageComposer` (web-ui) | Takes files: `onSend(body, kind, files)`, the attachments drawn under the box (`Attachments`), each uploaded through the project's uploads before the command — the same `Subidas` port every proof already uses. |

### customer_cauor — the first project

`Pedido` (tienda), `Inscripcion` (cursos) and `Pago` (pagos) declare their message event and
`PostMessage`; their admin records get the conversation from `RecordScreen.Activity`; the portal's
«Mi compra», «Mi inscripción» and «Mi pago» get `RecordConversation`. Notes are written by
`ADMINISTRAR`, `PAGOS`, `TIENDA`, `CURSOS` (each context its own); `awaiting_reply` feeds a
«Por responder» filter on each list and the portal's bell.

## Plan — one PR per library, in this order

1. **sincpro_framework**: `MessageEventMixin`, `PostMessage`, internal notes left out on reading,
   files as signed links, `message: true` in the contract. Tests: a payer cannot read or write a
   note; a file taken twice is refused; a message on a record outside the caller's reach is
   `AggregateNotFound`; the record's version does not move.
2. **web-ui**: `MessageComposer` with files.
3. **web-framework**: `useConversation`, `RecordScreen.Activity` with the composer,
   `RecordConversation`.
4. **customer_cauor**: the three records, the portal pages, «Por responder».

## Known limits

- A message cannot be withdrawn; a wrong one is answered by another. A file attached by mistake
  stays — an administrator removes it from storage by hand.
- `awaiting_reply` is computed on read: a list of a hundred thousand records with it as a filter
  needs its index (a stored column) — the project's decision, not this PRD's.
