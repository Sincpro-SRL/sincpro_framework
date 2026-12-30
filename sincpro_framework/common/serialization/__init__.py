"""How a value is written for whoever reads it next: `values_of` / `rebuilt` as JSON values and
back, `pack` / `unpack` as bytes, and `header_text` / `disposition` as the text of an HTTP header.
"""

from sincpro_framework.common.serialization.http_headers import disposition, header_text
from sincpro_framework.common.serialization.values import (
    pack,
    read_values,
    rebuilt,
    unpack,
    values_of,
)

__all__ = [
    "disposition",
    "header_text",
    "pack",
    "read_values",
    "rebuilt",
    "unpack",
    "values_of",
]
