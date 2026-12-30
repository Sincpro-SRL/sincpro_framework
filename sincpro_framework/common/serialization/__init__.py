"""How a value is written for whoever reads it next: `values_of` as JSON values, `read_values` and
`rebuilt` back; `document_text` and `document_version` as a file that describes models; `header_text`
and `disposition` as the text of an HTTP header."""

from sincpro_framework.common.serialization.documents import document_text, document_version
from sincpro_framework.common.serialization.http_headers import disposition, header_text
from sincpro_framework.common.serialization.values import read_values, rebuilt, values_of

__all__ = [
    "disposition",
    "document_text",
    "document_version",
    "header_text",
    "read_values",
    "rebuilt",
    "values_of",
]
