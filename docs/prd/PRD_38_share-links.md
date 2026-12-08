# PRD_38: Share links — a record opened by its link, as the person it was shared for, and nothing else

- **Status**: proposed. Nothing built.
- **Builds on**: PRD_34 / PRD_35 (identities, one door per job), the `TokenIssuer` (short bearer
  tokens, `scope`), `ObjectLinks` (signed links that end), PRD_37 (messages on a record — what a
  link most often lets someone do).
- **Asked by**: customer_cauor (CAUOR) — an order, an enrollment or a payment sent to someone as a
  link: they open it without signing in, see it, pay it, answer in its conversation. Odoo's
  `portal.mixin` (`access_token`, «Share») is the reference.

## Problem

Today a record is reached only by signing in. A colegiado who forgot the password cannot pay
the order the college sent; the college cannot send «your enrollment, pay here» on WhatsApp; a
course's enrollment already works around it with its own private code (`acceso`, CAUOR's
`ConsultarInscripcion`) — one project's answer, with its own hash, its own endpoint, its own
rules. Every project that needs it writes it again, and each copy is a door nobody reviewed.

## The rule — acting as someone, on one record, for some things, for a while

A share link is **not** a session of that person. Whoever holds it acts **as the person it was
shared for** (so the history says who, and the record's own rules of «whose is it» hold) **only
on that one record**, **only for the abilities the link names**, **until it ends or is
revoked**. Anything else the same request asks — another record, a list, the person's profile —
is refused as if nobody had signed in.

| Odoo | This |
|---|---|
| `access_token` per record, never ends unless regenerated | one `Share` per grant: ends (`until`), revocable one by one, several per record |
| the token reads the document and posts in its chatter as the partner | `abilities` say what it may: `read`, `message`, the project's own (`pay`) |
| the token travels in the URL of every request | the link is exchanged once for a short token scoped to the record; the URL token is not a bearer |

## The API

```python
shares = Shares(store, issuer=CauorSesiones, links=storage)        # the project holds one

link = shares.share(pedido, as_identity="user:CERV00256",
                    abilities={"read", "message", "pay"}, until=timedelta(days=7))
# -> "https://cauor.org.bo/compartido/<id>.<signature>"
shares.revoke(share_id)                    # ends it now; every token it gave ends with it
shares.of(pedido)                          # who it was shared for, by whom, until when, used when
```

- **`@shareable(abilities={"pay": CommandPagarPedido, "message": CommandEscribirEnPedido})`** on
  the entity: which commands each ability opens. `read` is the record's own reading (its `Get`,
  its `DomainEvents`) — always, and only it.
- **Opening** (`GET /api/shares/<token>` → its page): the signature and the end checked, the
  share read (revoked, ended, record gone → one answer: «este enlace ya no es válido»), then a
  short bearer token issued by the project's `TokenIssuer` for the shared identity with a scope
  that names the record: `share:<share_id>` — never the person's roles.
- **Every call with that token**: `AccessControl` asks the share first — the command must be one
  its abilities open, its target (`entity_tags`' targets: the `id` the command names) must be
  the shared record, and the share must still stand (revocation reaches a token already issued).
  Then the person's own rules, as if they had called: a share never gives more than its person
  has.
- **Audit**: every event recorded through a share carries it (`via_share`), and the share records
  its uses (`ShareOpened`, last use, how many). Sharing and revoking are events of the record.

## What is refused, and held by a test

- A share token calling another record, a list, a search, an export: refused, the same answer as
  unauthenticated (it says nothing of what exists).
- A share of a person who lost the right (an account deactivated, a permission revoked): the call
  is refused — the person's rules still hold.
- A revoked or ended share: refused at once, also for a token it issued a minute ago.
- The link guessed or edited: its signature fails; nothing is read before it is checked.
- A share token minting another share: refused — sharing is the staff's and the owner's, signed in.

## customer_cauor — the first project

`Pedido`, `Inscripcion` and `Pago` are `@shareable`: «Compartir enlace» on the admin's record
(read, message, pay — until 7 days), and on the portal for the owner. The page a link opens is
the same record page the portal has, without the portal's menu. `ConsultarInscripcion`'s private
code becomes a share of its enrollment.

## Plan

1. **sincpro_framework**: `Shares` (store, links, issuer), `@shareable`, the scope check in
   `AccessControl`, `via_share` on events, the tests above.
2. **web-framework**: «Compartir enlace» on `RecordScreen` for a `@shareable` entity (abilities,
   duration, copy the link, the list of shares with «Revocar»); a share page host that opens the
   record with the scoped token.
3. **customer_cauor**: the three records; the share page; the enrollment's code moved to it.

## Known limits

- A link forwarded by its holder works for whoever has it — like Odoo's. Shorter `until` and
  revoking are the answer; a link that also asks a code sent apart is a later option.
- A share does not see what changed in the person's account after it was made; it reads the
  record as it stands, through the person's rules at the moment of each call.
