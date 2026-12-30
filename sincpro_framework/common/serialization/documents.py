"""A document that describes models — the contract of a client, a metamodel — as it is written and
tagged: the same code writes the same bytes, so a diff shows only what changed.

    document_text({"models": {"Contact": {"properties": {"name": …, "address": …}}}})
        ->  '{\n  "models": …\n}\n'        indented, a final newline
    document_version(document)              ->  "9b1c…"

Context: the names of the models, of the operations and of whatever else is looked up by its name are
sorted, and mean the same in any order. **The fields of a model are not**: they stay as they were
declared, which is the order a form shows them in when nobody says another one.
"""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

FIELDS = "properties"
"""Where a JSON Schema has the fields of a model, each one under its name."""


def _in_order(value: Any, fields: bool = False) -> Any:
    """`value` with the keys of each object sorted, but those of the fields of a model."""
    if isinstance(value, Mapping):
        return {
            name: _in_order(value[name], name == FIELDS and not fields)
            for name in (value if fields else sorted(value))
        }
    if isinstance(value, list | tuple):
        return [_in_order(one) for one in value]
    return value


def document_text(document: Mapping[str, Any]) -> str:
    """A document as JSON, for a file or an answer."""
    written = json.dumps(_in_order(document), indent=2, ensure_ascii=False, default=str)
    return written + "\n"


def document_version(document: Mapping[str, Any]) -> str:
    """The fingerprint of everything a document says besides its own `version` — the order of the
    fields too, so whoever holds it reads it again when they are moved."""
    said = {name: value for name, value in document.items() if name != "version"}
    written = json.dumps(_in_order(said), separators=(",", ":"), default=str)
    return hashlib.sha256(written.encode()).hexdigest()
