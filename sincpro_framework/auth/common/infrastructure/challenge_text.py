"""What a `WWW-Authenticate` challenge may carry: ASCII only — what RFC 6750 §3 allows in its
`error_description` (`%x20-21 / %x23-5B / %x5D-7E`) and what every HTTP client reads.

    challenge_quoted('token vencido: inicie sesión')   ->  "token vencido: inicie sesion"
    challenge_quoted('token "expired" C:\\tmp')       ->  "token 'expired' C:tmp"
    ascii_challenge('Basic realm="Facturación"')       ->  'Basic realm="Facturacion"'

Context: a refusal's reason is a sentence for a person, often in Spanish; a header is not where
it is read — the problem body keeps it whole. In the header its accents are dropped (`ó` → `o`,
`ñ` → `n`) and what has no ASCII form is left out, so httpx, curl and a browser all take the
401 instead of refusing the response.
"""

import unicodedata


def _ascii(text: str) -> str:
    """`text` in printable ASCII: accents dropped by their decomposition, the rest left out."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(one for one in decomposed if " " <= one <= "~")


def challenge_quoted(text: str) -> str:
    """`text` safe inside a quoted challenge parameter — the set RFC 6750 §3 allows: printable
    ASCII, a `"` written as `'`, a `\\` left out (it is outside the set, escaped or not)."""
    return _ascii(text).replace("\\", "").replace('"', "'")


def ascii_challenge(challenge: str) -> str:
    """A whole challenge in printable ASCII — what any provider's answers are passed through
    before they reach a header, so one written by a project cannot break the response."""
    return challenge if challenge.isascii() and challenge.isprintable() else _ascii(challenge)
