# Language and messages

Language can affect the data represented by a value object, the text returned to a caller and
the execution context that selects a locale. Keep these three concerns explicit.

## Whose language does a value describe?

A product can have names in two languages while a single request has one preferred locale.
Changing the request locale should select a representation without overwriting either stored
name. A translated error message adds another concern: clients still need a stable way to
classify the failure when its displayed text changes.

| Concern | Where it belongs |
|---|---|
| Several translations of a stored value | A domain value such as `MultiLanguage`, with a mapping appropriate to the repository |
| The caller's language | A validated execution context value determined by the host |
| An operation's user-facing message | A message with stable business meaning and a translation appropriate to the response |

A project that stores translations should decide what happens when a translation is unavailable.
A project that localizes errors should preserve the machine-readable failure kind and field
information even when the displayed message changes. Check locale propagation in any remote
or asynchronous path that depends on it.

[Context](context.md#scope) · [Failures](failures.md) ·
[Language handling through entrypoints](../../tests/entrypoints/test_call_language.py)
