"""`Uploads`: a file that arrives from outside — taken only when it is what was allowed, judged by its
first bytes (`sniff`) and its size, never by its name nor by the `Content-Type` it came with.

    ticket = storage.publish("inbox/scan.pdf", Access.WRITE, timedelta(minutes=5), max_uses=1,
                             types=[FileType.PDF], max_bytes=10 * MB)
    storage.upload(ticket.id, request_body)                 ->  ObjectRef(content_type="application/pdf")
    storage.upload(ticket.id, b"MZ\\x90...")                 ->  FileRefused(TYPE_NOT_ALLOWED), nothing stored
    storage.validate("inbox/scan.pdf", [FileType.PDF], 10 * MB)   ->  FileType.PDF

Context: an upload has two shapes in the industry and both end here. The client sends the bytes
to the service with the publication's id — `upload` checks the conditions the publication was made
with, the way a bucket checks a presigned POST policy — or straight to the bucket with a presigned
URL (`direct(key, Access.WRITE)`), which checks nothing of the content: the use case that claims
the object then `validate`s it. A refused upload leaves nothing stored and its use unspent.
"""

import io
from collections.abc import Collection
from typing import BinaryIO

from sincpro_framework.data_layer.object_storage.domain.exceptions import FileRefused
from sincpro_framework.data_layer.object_storage.domain.file_types import (
    SNIFF_BYTES,
    FileRefusal,
    FileType,
    sniff,
)
from sincpro_framework.data_layer.object_storage.domain.object_store import (
    Access,
    ObjectRef,
)
from sincpro_framework.data_layer.object_storage.services.objects import Objects
from sincpro_framework.data_layer.object_storage.services.publications import (
    Publications,
)
from sincpro_framework.data_layer.object_storage.services.transfers import Transfers


def _judged(
    head: bytes, size: int | None, types: Collection[FileType], max_bytes: int | None
) -> FileType | None:
    """The type `head` says, when the file is taken — `FileRefused` when it is empty, past
    `max_bytes` (when its `size` is known), or of none of `types` (any, when empty)."""
    if not head:
        raise FileRefused(FileRefusal.EMPTY, "the file is empty")
    if max_bytes is not None and size is not None and size > max_bytes:
        raise FileRefused(
            FileRefusal.TOO_LARGE,
            f"a file is taken up to {max_bytes} bytes",
            max_bytes=max_bytes,
        )
    found = sniff(head)
    if types and found not in types:
        allowed = ", ".join(sorted(one.name for one in types))
        raise FileRefused(
            FileRefusal.TYPE_NOT_ALLOWED,
            f"the file is {found.name if found else 'of no known type'}; taken: {allowed}",
            found,
            types,
        )
    return found


class _Bounded(io.RawIOBase):
    """The bytes already read (`head`) and then the rest of `data` — `FileRefused` the moment
    they pass `max_bytes`, so a store writing them aborts and keeps nothing."""

    def __init__(self, head: bytes, data: BinaryIO, max_bytes: int | None) -> None:
        self.head = memoryview(head)
        self.data = data
        self.max_bytes = max_bytes
        self.read_so_far = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        if self.head:
            count = min(len(buffer), len(self.head))
            buffer[:count] = self.head[:count]
            self.head = self.head[count:]
        else:
            part = self.data.read(len(buffer))
            count = len(part)
            buffer[:count] = part
        self.read_so_far += count
        if self.max_bytes is not None and self.read_so_far > self.max_bytes:
            raise FileRefused(
                FileRefusal.TOO_LARGE,
                f"a file is taken up to {self.max_bytes} bytes",
                max_bytes=self.max_bytes,
            )
        return count


class Uploads:
    """Files taken from outside: by a publication's id, or judged once in the store."""

    def __init__(
        self, objects: Objects, transfers: Transfers, publications: Publications
    ) -> None:
        self.objects = objects
        self.transfers = transfers
        self.publications = publications

    def validate(
        self, key: str, types: Collection[FileType] = (), max_bytes: int | None = None
    ) -> FileType | None:
        """The type of the object under `key` when it is one of `types` (any, when empty) and
        up to `max_bytes` — `FileRefused` otherwise, the object left where it is. What a use
        case asks of a file uploaded straight to the bucket before it claims it. Reads only its
        first `SNIFF_BYTES`."""
        with self.transfers.stream(key) as streamed:
            head = streamed.read(SNIFF_BYTES)
            return _judged(head, streamed.ref.size, types, max_bytes)

    def upload(
        self, id: str, data: bytes | BinaryIO, content_type: str | None = None
    ) -> ObjectRef:
        """`data` stored under the key the publication `id` opens to write, when it is what the
        publication allows (`types`, `max_bytes`); its content type the one its bytes say, else
        `content_type`, and its `filename` the publication's.

        1. The publication opens to write — nothing spent yet; `PublicationRefused` otherwise.
        2. Its first bytes judged: empty, too large when its size is known (bytes, or a file
           that seeks — a spooled body), a type not allowed — `FileRefused`, its use unspent.
        3. One use spent: of two uploads racing for the last, one goes on.
        Final: stored as it is read — a stream that cannot seek and passes `max_bytes`
        midway is `FileRefused`, the store keeps nothing and the use stays spent.
        """
        opened = self.publications.opened(id, Access.WRITE, spend=False)
        stream = io.BytesIO(data) if isinstance(data, bytes) else data
        size = None
        if stream.seekable():
            start = stream.tell()
            size = stream.seek(0, io.SEEK_END) - start
            stream.seek(start)
        head = stream.read(SNIFF_BYTES)
        found = _judged(head, size, opened.types, opened.max_bytes)
        self.publications.opened(id, Access.WRITE, spend=True)
        filename = opened.metadata.get("filename")
        return self.objects.put(
            opened.key,
            io.BufferedReader(_Bounded(head, stream, opened.max_bytes)),
            found.value if found is not None else content_type,
            {"filename": filename} if isinstance(filename, str) else None,
        )
