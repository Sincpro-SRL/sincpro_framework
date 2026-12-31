"""Bytes as text that a URL, a header and a token carry with nothing to escape: base64url without
padding (RFC 4648 §5, the alphabet of RFC 7515).

    base64url_encode(b"\xfb\xef")   ->  "--8"
    base64url_decode("--8")         ->  b"\xfb\xef"
"""

import base64
import binascii
import re

ALPHABET = re.compile(r"[A-Za-z0-9_-]*")


def base64url_encode(raw: bytes) -> str:
    """`raw` as base64url, without padding."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def base64url_decode(text: str) -> bytes:
    """The bytes of an unpadded base64url `text`; `ValueError` for anything else.

    Context: strict, so two spellings of one value are never both read — of a signature, both would
    verify. A `+`, a `/` or padding is not base64url, and neither is a last character whose unused
    bits are set (RFC 4648 §3.5): it decodes to the same bytes as the canonical one.
    """
    if not ALPHABET.fullmatch(text):
        raise ValueError("not base64url")
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error as error:
        raise ValueError("not base64url") from error
    if base64url_encode(raw) != text:
        raise ValueError("not canonical base64url")
    return raw
