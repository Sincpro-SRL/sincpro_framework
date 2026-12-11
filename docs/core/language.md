# Language and messages

Three different things carry a language, and the framework keeps them apart:

| Concern | Where it lives | Type |
|---|---|---|
| A stored text in several languages (a product name, a label) | The domain value | `MultiLanguage` |
| The language of one call | The execution context | `ContextKey.LANG`, `ContextKey.PREFERRED_LANGS` |
| A refusal told to the caller | The failure answer | Title and guidance per `FailureKind`, in the call's language |

## The problem: one invoice, three languages, one database

A Bolivian distributor issues invoices in Spanish, shows its catalog to a Brazilian partner in
Portuguese, and lets an English-speaking auditor read refusals. If a product's name is one `str`,
a second language means a second column per language, or a translation table joined on every read.
If the request language is a global, two concurrent requests overwrite each other's choice. If an
error message is translated text only, a client that branches on the message breaks the day the
translation changes.

## The engineering concept

- **Language tags and fallback**: a language is a [BCP 47](https://www.rfc-editor.org/info/bcp47)
  tag (`es-BO`); a missing translation falls back by [RFC 4647 lookup](https://www.rfc-editor.org/rfc/rfc4647#section-3.4)
  (`es-BO` → `es` → default).
- **Content negotiation**: the caller states its preference with
  [`Accept-Language`](https://www.rfc-editor.org/rfc/rfc9110#name-accept-language) and the server
  picks the representation.
- **Stable machine-readable errors** ([RFC 9457 Problem Details](https://www.rfc-editor.org/rfc/rfc9457)):
  a client classifies a failure by its type, never by its human text.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Odoo translatable fields | A JSONB column per field, keyed by language | One column, every language; the shape Sincpro adopts |
| Django `gettext` + `django-modeltranslation` | Message catalogs for code; extra columns per language for data | Two mechanisms; a column per language |
| Translation table | `(entity, field, lang, text)` rows | Normalized; a join on every read |
| Locale in a thread-local | A global "current language" | Breaks with async code and thread pools |

## How Sincpro does it, and why

- **`MultiLanguage` is one value.** It is a `Mapping[str, str]` stored as one JSON document
  (`{"default": "Factura", "en": "Invoice"}`) through the `TranslatedText` column, so adding a
  language adds no column. `str(value)` answers the text in the call's language, so templates,
  logs and f-strings read the right one without passing the language around. `in_(tag)` asks for a
  specific language with RFC 4647 fallback. `with_(...)` answers a new value; the old one is
  untouched.
- **The call's language is execution context.** An entrance reads `Accept-Language`
  best-first into `ContextKey.PREFERRED_LANGS` and, when nothing set it, the first one becomes
  `ContextKey.LANG`. A `lang` the call carried (W3C baggage) wins over the header, and a
  `context_provider` that gives `ContextKey.LANG` (the user's saved language) wins over both.
  Because it is context, it reaches nested use cases, threads and remote calls like the tenant does.
- **A refusal keeps its kind.** The failure answer carries a stable `FailureKind`; its `title` and
  `guidance` are told in the call's language, while `detail` is the error's own message as the use
  case wrote it.

```mermaid
flowchart LR
    Header["Accept-Language: es-BO, es;q=0.9"] --> Preferred["PREFERRED_LANGS = [es-BO, es]"]
    Baggage["baggage lang=en"] --> Lang
    Provider["context_provider gives LANG"] --> Lang
    Preferred -->|"nothing set LANG"| Lang["ContextKey.LANG"]
    Lang --> Str["str(MultiLanguage)"]
    Lang --> Problem["refusal title and guidance"]
```

## Executable example

A stored name in several languages, read with fallback:

```python
from sincpro_framework.ddd import MultiLanguage

name = MultiLanguage("Factura", en="Invoice", es_BO="Factura (Bolivia)")
assert name["en"] == "Invoice"
assert name.in_("es-BO") == "Factura (Bolivia)"
assert name.in_("pt-BR") == "Factura"  # no Portuguese: the default
assert name.with_(pt="Fatura").in_("pt-BR") == "Fatura"
assert "pt" not in name
```

The call's language, from the header, read by a use case; and a refusal told in it:

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.entrypoints import FastApiGateway
from sincpro_framework.entrypoints.entrypoint.decorators import rest


class CommandGreet(DataTransferObject):
    name: str


class ResponseGreeting(DataTransferObject):
    text: str
    lang: str | None


class CommandClose(DataTransferObject):
    month: str


desk = UseFramework("desk", log_after_execution=False)
GREETING = MultiLanguage("Hello", es="Hola")


@desk.feature(CommandGreet)
@rest.post("/greetings")
class Greet(Feature):
    def execute(self, dto: CommandGreet) -> ResponseGreeting:
        return ResponseGreeting(
            text=f"{GREETING}, {dto.name}", lang=use_context().get(ContextKey.LANG)
        )


@desk.feature(CommandClose)
@rest.post("/closings")
class Close(Feature):
    def execute(self, dto: CommandClose) -> None:
        raise DomainError(f"{dto.month} is already closed")


client = TestClient(FastApiGateway([desk]).app())
greeted = client.post(
    "/desk/greetings", json={"name": "Ana"}, headers={"Accept-Language": "es-BO, es;q=0.9"}
).json()
assert greeted == {"text": "Hola, Ana", "lang": "es-BO"}

refused = client.post(
    "/desk/closings", json={"month": "2026-10"}, headers={"Accept-Language": "es"}
)
assert refused.status_code == 422
assert refused.json()["detail"] == "2026-10 is already closed"
```

## Reference

| Name | What it does |
|---|---|
| `MultiLanguage(default, **texts)` / `MultiLanguage({...})` | A text in several languages; tags normalized (`es_BO` → `es-BO`) |
| `value[tag]` | Exactly that language; `KeyError` when absent |
| `value.in_(tag)` | RFC 4647 fallback, then `default`, then `""` |
| `str(value)` | The text in `ContextKey.LANG`, else the first preferred language, else the default |
| `value.with_(**texts)` | A new value with those texts added or replaced |
| `TranslatedText` | The SQLAlchemy column type storing a `MultiLanguage` as JSON |
| `ContextKey.LANG` | The call's language |
| `ContextKey.PREFERRED_LANGS` | The caller's `Accept-Language`, best first |

## What it does not do

- It does not translate: every text is written by the project.
- It does not translate a use case's own error message; `detail` is what the use case raised.
- With no `Accept-Language`, no baggage and no provider, the call has no language and readers use
  the default text.

[MultiLanguage](../../sincpro_framework/ddd/multi_language.py) · [Context](context.md#scope) ·
[Failures](failures.md) · [Language tests](../../tests/entrypoints/test_call_language.py)
