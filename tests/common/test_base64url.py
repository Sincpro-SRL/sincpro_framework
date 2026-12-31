"""Bytes as text a URL, a header and a token carry: base64url without padding, read back only as it
is written."""

import pytest

from sincpro_framework.common.serialization import base64url_decode, base64url_encode


@pytest.mark.parametrize(
    "raw", [b"", b"a", b"ab", b"abc", b"\xfb\xef\xff", bytes(range(256))]
)
def test_what_is_written_is_read_back_and_needs_no_escape(raw: bytes) -> None:
    written = base64url_encode(raw)

    assert base64url_decode(written) == raw
    assert not set(written) & set("+/=")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("YWI=", "padding"),
        ("+-8", "the alphabet of base64"),
        ("YWI\n", "a line break after it"),
        ("Y", "a length no bytes have"),
        ("YWJ", "a last character with bits nobody reads"),
    ],
)
def test_another_spelling_is_refused(text: str, why: str) -> None:
    """`YWJ` decodes to the bytes of `YWI`: of a signature, both would verify."""
    with pytest.raises(ValueError, match="base64url"):
        base64url_decode(text)
