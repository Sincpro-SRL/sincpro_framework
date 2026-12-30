"""A file from outside is taken only when it is what was allowed — judged by its first bytes and
its size, never by its name nor by the type it came with — and a refused one leaves nothing
stored and its use unspent."""

import io
from datetime import timedelta

import pytest

from sincpro_framework.data_layer.object_storage import (
    Access,
    FileRefusal,
    FileRefused,
    FileType,
    ObjectStorage,
    sniff,
)
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore

PDF = b"%PDF-1.7\n1 0 obj"
EXE = b"MZ\x90\x00\x03"


def storage() -> ObjectStorage:
    return ObjectStorage(InMemoryObjectStore(), "the-service-secret")


def ticket(on: ObjectStorage, max_bytes: int | None = 1024) -> str:
    return on.publish(
        "inbox/scan.pdf",
        Access.WRITE,
        timedelta(minutes=5),
        max_uses=1,
        metadata={"filename": "Escaneo ñ.pdf"},
        types=[FileType.PDF],
        max_bytes=max_bytes,
    ).id


@pytest.mark.parametrize(
    ("head", "found"),
    [
        (PDF, FileType.PDF),
        (b"\x89PNG\r\n\x1a\n\x00", FileType.PNG),
        (b"\xff\xd8\xff\xe0", FileType.JPEG),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", FileType.WEBP),
        (b"\x00\x00\x00\x18ftypmp42", FileType.MP4),
        (b"\x00\x00\x00\x18ftypheic", FileType.HEIC),
        (b"ID3\x03", FileType.MP3),
        (b"PK\x03\x04[Content_Types].xml...word/document.xml", FileType.DOCX),
        (b"PK\x03\x04[Content_Types].xml...xl/workbook.xml", FileType.XLSX),
        (b"PK\x03\x04plain.txt", FileType.ZIP),
        (b"name,total\n", None),
        (EXE, None),
    ],
)
def test_sniff_tells_a_type_by_its_signature_only(
    head: bytes, found: FileType | None
) -> None:
    assert sniff(head) is found


def test_an_upload_of_an_allowed_type_is_stored_as_its_bytes_say() -> None:
    on = storage()

    stored = on.upload(ticket(on), io.BytesIO(PDF), "text/plain")

    assert stored.content_type == "application/pdf"
    assert stored.metadata == {"filename": "Escaneo ñ.pdf"}
    assert on.get("inbox/scan.pdf") == PDF


def test_a_refused_upload_stores_nothing_and_its_use_stays_for_the_right_file() -> None:
    on = storage()
    id = ticket(on)

    with pytest.raises(FileRefused) as wrong:
        on.upload(id, EXE, "application/pdf")
    with pytest.raises(FileRefused) as large:
        on.upload(id, io.BytesIO(PDF + b"x" * 2048))
    with pytest.raises(FileRefused) as empty:
        on.upload(id, b"")

    assert (wrong.value.reason, wrong.value.found) == (FileRefusal.TYPE_NOT_ALLOWED, None)
    assert large.value.reason is FileRefusal.TOO_LARGE
    assert empty.value.reason is FileRefusal.EMPTY
    assert not on.exists("inbox/scan.pdf")
    assert on.upload(id, PDF).size == len(PDF)


class _Unseekable(io.RawIOBase):
    """A body that arrives and cannot be measured first — a socket."""

    def __init__(self, data: bytes) -> None:
        self.data = io.BytesIO(data)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        read = self.data.read(len(buffer))
        buffer[: len(read)] = read
        return len(read)


def test_a_stream_that_passes_its_bound_midway_leaves_nothing_stored() -> None:
    on = storage()

    with pytest.raises(FileRefused, match="up to 16 bytes"):
        on.upload(ticket(on, max_bytes=16), io.BufferedReader(_Unseekable(PDF * 4)))

    assert not on.exists("inbox/scan.pdf")


def test_validate_judges_an_object_uploaded_straight_to_the_bucket() -> None:
    on = storage()
    on.put("inbox/direct.pdf", PDF)
    on.put("inbox/direct.exe", EXE)

    assert on.validate("inbox/direct.pdf", [FileType.PDF, FileType.PNG], 1024) is FileType.PDF
    with pytest.raises(FileRefused) as refused:
        on.validate("inbox/direct.exe", [FileType.PDF])
    with pytest.raises(FileRefused, match="up to 4 bytes"):
        on.validate("inbox/direct.pdf", max_bytes=4)
    assert refused.value.reason is FileRefusal.TYPE_NOT_ALLOWED
    assert on.exists("inbox/direct.exe")
