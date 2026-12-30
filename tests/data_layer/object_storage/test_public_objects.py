"""A public object is read at a URL that never changes — the CDN's, else the gateway's — and
nothing outside its prefix is ever reached through it."""

import pytest

from sincpro_framework.data_layer.object_storage import ObjectNotFound, ObjectStorage
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore
from sincpro_framework.exceptions import ProgrammingError


def storage(base_url: str | None = "https://cdn.acme.bo") -> ObjectStorage:
    on = ObjectStorage(
        InMemoryObjectStore(), "secret", public_prefix="public/", public_base_url=base_url
    )
    on.put("public/organs/logo ñ.png", b"\x89PNG")
    on.put("receipts/7.pdf", b"%PDF-")
    return on


def test_a_public_key_has_a_url_for_good_and_every_other_none() -> None:
    on = storage()

    assert on.public_url("public/organs/logo ñ.png") == (
        "https://cdn.acme.bo/public/organs/logo%20%C3%B1.png"
    )
    assert on.public_url("receipts/7.pdf") is None
    assert storage(None).public_url("public/organs/logo ñ.png") is None
    assert storage(None).public_url("public/a.png", "/media") == "/media/public/a.png"


@pytest.mark.parametrize(
    "key",
    [
        "receipts/7.pdf",
        "public/../receipts/7.pdf",
        "public/./organs/logo ñ.png",
        "public//receipts/7.pdf",
        "public\\..\\receipts/7.pdf",
        "public/organs/\x00.png",
        "publicity/7.pdf",
    ],
)
def test_nothing_outside_the_prefix_is_reached(key: str) -> None:
    on = storage()

    with pytest.raises(ObjectNotFound):
        on.stream_public(key)
    assert on.public_url(key) is None


def test_a_public_object_is_streamed() -> None:
    with storage().stream_public("public/organs/logo ñ.png") as streamed:
        assert streamed.read() == b"\x89PNG"


@pytest.mark.parametrize("prefix", ["public", "/", ""])
def test_a_prefix_is_a_folder(prefix: str) -> None:
    with pytest.raises(ProgrammingError, match="ending in '/'"):
        ObjectStorage(InMemoryObjectStore(), "secret", public_prefix=prefix)
