"""Any value a use case touches, written as JSON values without failing.

json_values(Money("6.96", "USD"))   ->  {"amount": "6.96", "currency": "USD"}
"""

import dataclasses
import math
import re
from collections.abc import Mapping
from datetime import date, time
from enum import Enum
from typing import Any

from sincpro_framework.ddd import EntityCollection, RelationNotResolved

_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
"""Where an object without a text of its own lives in memory: another on every run."""


def json_values(value: Any, inside: tuple[int, ...] = ()) -> Any:
    """`value` as JSON values: a model by its dump, a dataclass field by field, a collection
    element by element, a relation's records as a page of them; a moment in ISO 8601, bytes as
    text; anything else as its text. It never fails and never reads the database: a value that
    cannot be written answers its type, one that contains itself says so, and a relation nobody
    asked for is left out of its record. `inside` are the values this one is written within.
    """
    if isinstance(value, Enum):
        return json_values(value.value, inside)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "backslashreplace")
    if isinstance(value, (date, time)):
        return value.isoformat()
    if id(value) in inside:
        return f"<{type(value).__name__} that contains itself>"
    within = (*inside, id(value))
    try:
        if isinstance(value, EntityCollection):
            return {"items": [json_values(one, within) for one in value]}
        if hasattr(value, "model_dump"):
            try:
                return json_values(value.model_dump(mode="json"), within)
            except ValueError:  # bytes no text holds, somewhere in it: field by field
                fields_of = type(value).model_fields
                return {one: json_values(getattr(value, one), within) for one in fields_of}
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            state = getattr(value, "_sa_instance_state", None)
            unloaded = state.unloaded if state is not None else ()
            fields: dict[str, Any] = {}
            for one in dataclasses.fields(value):
                if one.name in unloaded:
                    continue
                try:
                    fields[one.name] = json_values(getattr(value, one.name), within)
                except RelationNotResolved:
                    continue
                except Exception as error:
                    fields[one.name] = f"<{type(error).__name__}>"
            return fields
        if isinstance(value, Mapping):
            return {str(key): json_values(one, within) for key, one in value.items()}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [json_values(one, within) for one in value]
        return _ADDRESS.sub("", str(value))
    except Exception:
        return f"<{type(value).__name__}>"
