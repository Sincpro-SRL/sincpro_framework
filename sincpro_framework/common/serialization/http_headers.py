"""What an HTTP header value may carry: printable ASCII (RFC 9110 §5.5) — text written for a person,
often in Spanish, made fit for it.

    header_text("Órgano ñ.jpg")                    ->  "Organo n.jpg"
    header_text("token vencido: inicie sesión")    ->  "token vencido: inicie sesion"
    header_text("línea\\r\\nX-Injected: 1 ✓")          ->  "lineaX-Injected: 1 "
    disposition("attachment", "Órganos — 2026.xlsx")
    ->  attachment; filename="Organos  2026.xlsx"; filename*=UTF-8''%C3%93rganos%20%E2%80%94%202026.xlsx

Context: `Content-Disposition`'s plain `filename`, `WWW-Authenticate`'s `realm` and
`error_description` — wherever a header repeats a sentence, the body or the RFC 5987 form keeps it
whole and the header keeps what every client reads. Accents are dropped by their decomposition;
what has no ASCII form — a control character, a symbol — is left out, so no value splits a header.
"""

import unicodedata
from urllib.parse import quote


def header_text(text: str) -> str:
    """`text` in printable ASCII: accents dropped by their decomposition, the rest left out."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(one for one in decomposed if " " <= one <= "~")


def disposition(kind: str, name: str) -> str:
    """A `Content-Disposition` that keeps a file's name in any language (RFC 6266): in ASCII for
    old clients (`header_text`, its quotes and backslashes left out), whole in UTF-8 for the
    rest — `kind` is `inline` to see it, `attachment` to save it."""
    plain = header_text(name).replace('"', "").replace("\\", "")
    return f"{kind}; filename=\"{plain or 'file'}\"; filename*=UTF-8''{quote(name)}"
