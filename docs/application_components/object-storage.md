# Object storage and temporary access

The object storage facility reads or writes file bytes through a provider. Published tokens can authorize a narrowly scoped object operation under a configured time or use limit. A domain record normally stores a reference and access metadata separately from the bytes.

## When does an upload become an attachment?

Uploading bytes and committing a business record can finish at different times. If the record write fails, the object may exist without an invoice pointing to it. Give the object a recoverable identity and decide who cleans up abandoned uploads. A temporary access token controls an operation on the object; Billing still owns attachment policy.

Coordinate an uploaded object with the business record that refers to it. Define how an abandoned upload is cleaned up and how a client retries after object creation but before the record commits.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Objects by key

```python
from datetime import timedelta

from sincpro_framework.data_layer.object_storage import ObjectAlreadyExists, ObjectStorage
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore

storage = ObjectStorage(InMemoryObjectStore(), "the-service-secret")

stored = storage.put("exports/invoices.csv", b"number,total\nF-1,100\n", "text/csv", {"filename": "facturas.csv"})
assert (stored.size, stored.metadata) == (21, {"filename": "facturas.csv"})

assert storage.get("exports/invoices.csv").startswith(b"number")
opened = storage.open("exports/invoices.csv")                # the bytes and what they are, in one read
assert (opened.ref.content_type, opened.ref.metadata["filename"]) == ("text/csv", "facturas.csv")
assert storage.exists("exports/invoices.csv")
assert list(storage.keys("exports/")) == ["exports/invoices.csv"]

storage.put("claims/upload-7", b"", if_absent=True)          # only when nothing is there
try:
    storage.put("claims/upload-7", b"", if_absent=True)
except ObjectAlreadyExists:
    pass                                                    # another writer came first

storage.put("inbox/scan.pdf", b"%PDF-1.7", metadata={"filename": "scan.pdf"}, expires_in=timedelta(hours=1))
taken = storage.take("inbox/scan.pdf")                      # read and deleted, once on any replica
assert taken.data == b"%PDF-1.7" and not storage.exists("inbox/scan.pdf")
```

### Whole, or by parts

```python
import csv
import hashlib
import io

from sincpro_framework.data_layer.object_storage.adapters.local import LocalObjectStore

storage.put("exports/movements.csv", b"account,amount\n1101,100\n1102,250\n", "text/csv")

with storage.stream("exports/movements.csv") as exported:     # ObjectStream: a binary file
    assert exported.ref.content_type == "text/csv"            # and what the object is
    rows = list(csv.DictReader(io.TextIOWrapper(exported, "utf-8")))
assert rows[1] == {"account": "1102", "amount": "250"}

with storage.stream("exports/movements.csv") as exported:
    fingerprint = hashlib.file_digest(exported, "sha256").hexdigest()

archive = ObjectStorage(LocalObjectStore("archive"))
with storage.stream("exports/movements.csv") as exported:     # store to store, a part at a time
    archive.put("2026/movements.csv", exported, exported.ref.content_type)
assert archive.get("2026/movements.csv") == storage.get("exports/movements.csv")

parts = list(storage.stream("exports/movements.csv").chunks(16))   # 1 MiB when no size is given
assert parts[0] == b"account,amount\n1"
```

### From a URL into the store

```python
import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sincpro_framework.data_layer.object_storage import FetchRefusal, FetchRefused

Path("public").mkdir()
Path("public/scan.pdf").write_bytes(b"%PDF-1.7" + b"x" * 4096)
origin = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(SimpleHTTPRequestHandler, directory="public"))
threading.Thread(target=origin.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{origin.server_address[1]}/scan.pdf"

fetched = storage.fetch(url, "inbox/scan.pdf", max_bytes=10 * 1024 * 1024, metadata={"filename": "scan.pdf"})
assert (fetched.size, fetched.content_type) == (4104, "application/pdf")     # what its server said

try:
    storage.fetch(url, "inbox/too-big.pdf", max_bytes=1024)
except FetchRefused as refused:
    assert refused.reason is FetchRefusal.TOO_LARGE
assert not storage.exists("inbox/too-big.pdf")                               # nothing of it kept
origin.shutdown()
```

### Publishing: an id, its time, its uses

```python
from datetime import timedelta

from sincpro_framework.data_layer.object_storage import Access, PublicationRefused, Refusal

published = storage.publish(
    "exports/invoices.csv",
    Access.READ,                      # Access.WRITE: whoever holds the id uploads under the key
    expires_in=timedelta(hours=1),
    max_uses=1,                       # None: every time while it lives
    metadata={"filename": "facturas.csv"},
)

assert storage.check(published.id, Access.READ).uses == 0     # nothing spent: a preview, a HEAD
opened = storage.redeem(published.id, Access.READ)            # one use spent, atomically
assert (opened.key, opened.uses) == ("exports/invoices.csv", 1)

try:
    storage.redeem(published.id, Access.READ)
except PublicationRefused as refused:
    assert refused.reason is Refusal.USED_UP
    assert refused.publication.key == "exports/invoices.csv"
```

### Two accesses, one id: upload, then claim

```python
from sincpro_framework.data_layer.object_storage import Grant

ticket = storage.publish(
    "inbox/contract.pdf",
    Access.WRITE,
    timedelta(minutes=5),                                     # the link to upload: short
    max_uses=1,
    metadata={"filename": "contract.pdf"},
    then=Grant(access=Access.READ, expires_in=timedelta(hours=1), max_uses=1),   # the upload waits
)

storage.redeem(ticket.id, Access.WRITE)                       # the route of the upload
storage.put(ticket.key, b"%PDF-1.7", expires_in=timedelta(hours=1))

preview = storage.check(ticket.id, Access.READ)               # a preview: nothing spent
assert preview.metadata["filename"] == "contract.pdf"

claimed = storage.redeem(ticket.id, Access.READ)              # the confirmation: once
assert storage.take(claimed.key).data == b"%PDF-1.7"
```

### The entrypoint's side

```python
from collections.abc import Iterator
from typing import BinaryIO

from sincpro_framework.common.failures import problem_of


def download_route(id: str) -> tuple[int, dict[str, str], Iterator[bytes]]:
    """`GET /files/{id}` of the host's own — what Starlette's `RedirectResponse` or
    `StreamingResponse` answers, or what the refusal says — its status the problem's, as every
    wire answers it: 410 ended or used up, 404 unknown, 403 forged."""
    try:
        opened = storage.redeem(id, Access.READ)
    except PublicationRefused as refused:
        return problem_of(refused).status, {}, iter(())
    url = storage.direct(opened.key)
    if url:
        return 307, {"Location": url}, iter(())
    streamed = storage.stream(opened.key)
    said = {"Content-Type": streamed.ref.content_type, "Content-Length": str(streamed.ref.size)}
    return 200, said, streamed.chunks()


link = storage.publish("exports/invoices.csv", max_uses=1)
url = f"https://api.acme.bo/files/{link.id}"          # what the caller is handed
status, said, body = download_route(link.id)
assert (status, b"".join(body)) == (200, storage.get("exports/invoices.csv"))
assert download_route(link.id)[0] == 410


def upload_route(id: str, file: BinaryIO, content_type: str) -> int:
    """`POST /uploads/{id}` — a multipart part's file (Starlette's `UploadFile.file`, on disk past
    1 MB), or a raw body (`curl -T`) written to a `tempfile.SpooledTemporaryFile` first."""
    try:
        opened = storage.redeem(id, Access.WRITE)
    except PublicationRefused:
        return 403
    storage.put(opened.key, file, content_type, {"filename": opened.metadata.get("filename", "")})
    return 201


ticket = storage.publish("inbox/scan.pdf", Access.WRITE, timedelta(minutes=5), max_uses=1, metadata={"filename": "scan.pdf"})
assert upload_route(ticket.id, io.BytesIO(b"%PDF-1.7"), "application/pdf") == 201
assert storage.find("inbox/scan.pdf").metadata == {"filename": "scan.pdf"}
```

### A record that holds a file

```python
from dataclasses import dataclass

from sincpro_framework.ddd import Entity, Presentation, ResponseRecord, StoredFile, Widget, linking


@dataclass(kw_only=True)
class Organ(Entity):
    name: str = ""
    photo: StoredFile | None = None

    presentation = Presentation["Organ"](widgets=lambda o: {o.photo: Widget.IMAGE})


class ResponseOrgan(ResponseRecord):
    organ: Organ


photo = StoredFile.of(storage.put("photos/01a1e.jpg", b"\xff\xd8", metadata={"filename": "Directorio.jpg"}))
assert (photo.name, photo.content_type) == ("Directorio.jpg", "image/jpeg")
```

```python
import io

from PIL import Image

from sincpro_framework.data_layer.object_storage import ImageRefusal, ImageRefused
from sincpro_framework.data_layer.object_storage.adapters.pillow_images import PillowImages

pictures = ObjectStorage(InMemoryObjectStore(), "the-service-secret", images=PillowImages())
camera = io.BytesIO()
Image.new("RGB", (4032, 3024), "navy").save(camera, "JPEG")

put = pictures.put_image("photos/01a1f.jpg", camera.getvalue(), "Tribunal de Honor.jpg")
tribunal = StoredFile.of(*put)                     # the original, and its renditions
assert (tribunal.width, tribunal.rendition("thumb").width) == (4032, 320)
assert tribunal.keys == ["photos/01a1f.jpg", "photos/01a1f@thumb.webp", "photos/01a1f@view.webp"]

try:
    pictures.put_image("photos/statute.jpg", b"%PDF-1.7", "statute.jpg")
except ImageRefused as refused:
    assert refused.reason is ImageRefusal.NOT_AN_IMAGE    # and nothing was stored
assert not pictures.exists("photos/statute.jpg")
```

```python
token = storage.link(photo.key, timedelta(hours=1))
assert storage.linked(token).key == "photos/01a1e.jpg"     # PublicationRefused once it ended
```

```python
answer = ResponseOrgan(organ=Organ(name="Directorio", photo=photo))
with linking(lambda key: f"/files/{storage.link(key)}"):
    written = answer.model_dump(mode="json")["organ"]["photo"]
assert written["name"] == "Directorio.jpg" and written["url"].startswith("/files/")
assert "url" not in answer.model_dump(mode="json")["organ"]["photo"]     # outside, no link

with linking(lambda key: f"/files/{storage.link(key)}"):
    shown = ResponseOrgan(organ=Organ(photo=tribunal)).model_dump(mode="json")["organ"]["photo"]
assert [one["name"] for one in shown["renditions"]] == ["thumb", "view"]   # each with its url
```

### Public files: a URL for good

```python
from sincpro_framework.data_layer.object_storage import ObjectNotFound

site = ObjectStorage(
    InMemoryObjectStore(),
    "the-service-secret",
    public_prefix="public/",                       # a folder: "public" would open "publicity/"
    public_base_url="https://cdn.acme.bo",         # the bucket's or the CDN's
)
site.put("public/organs/logo.png", b"\x89PNG\r\n\x1a\n")
assert site.public_url("public/organs/logo.png") == "https://cdn.acme.bo/public/organs/logo.png"
assert site.public_url("receipts/7.pdf") is None                  # private: signed, as always
try:
    site.stream_public("public/../receipts/7.pdf")                # never outside the prefix
except ObjectNotFound:
    pass
```

### What an upload may be

```python
from sincpro_framework.data_layer.object_storage import FileRefusal, FileRefused, FileType, sniff

assert sniff(b"%PDF-1.7") is FileType.PDF and FileType.PDF == "application/pdf"
assert sniff(b"name,total\n") is None

ticket = storage.publish(
    "inbox/invoice.pdf",
    Access.WRITE,
    timedelta(minutes=5),
    max_uses=1,
    metadata={"filename": "Factura 7.pdf"},
    types=[FileType.PDF, FileType.PNG, FileType.JPEG],    # what the upload may be
    max_bytes=10 * 1024 * 1024,                           # and how large
)
try:
    storage.upload(ticket.id, b"MZ\x90\x00 an executable", "application/pdf")
except FileRefused as refused:
    assert refused.reason is FileRefusal.TYPE_NOT_ALLOWED  # nothing stored, the use not spent
stored = storage.upload(ticket.id, io.BytesIO(b"%PDF-1.7 ..."), "text/plain")
assert stored.content_type == "application/pdf"            # what its bytes say
assert stored.metadata == {"filename": "Factura 7.pdf"}
```

```python
storage.put("inbox/direct.pdf", b"%PDF-1.7 ...")                          # as the bucket took it
assert storage.validate("inbox/direct.pdf", [FileType.PDF], 10 * 1024 * 1024) is FileType.PDF
```

```python
refused = problem_of(FileRefused(FileRefusal.TOO_LARGE, "a file is taken up to 8 bytes", max_bytes=8))
assert (refused.status, refused.reason, refused.extensions) == (413, "FILE_TOO_LARGE", {"max_bytes": 8})
```

### The stores

```python
import boto3
from botocore.config import Config

from sincpro_framework.data_layer.object_storage.adapters.s3_compatible import (
    S3CompatibleObjectStore,
)

client = boto3.client(
    "s3",
    region_name="nyc3",
    endpoint_url="https://nyc3.digitaloceanspaces.com",
    aws_access_key_id="the-key",
    aws_secret_access_key="the-secret",
    config=Config(signature_version="s3v4", retries={"max_attempts": 3}, connect_timeout=2),
)
s3_store = S3CompatibleObjectStore(
    "documents",
    client,
    prefix="billing/",
    put_options={"ServerSideEncryption": "AES256", "StorageClass": "STANDARD_IA"},
)
assert s3_store.presign("a.pdf", Access.READ, timedelta(minutes=5)).startswith(
    "https://nyc3.digitaloceanspaces.com/documents/billing/a.pdf?"
)
```

```python
from collections.abc import Iterator, Mapping
from datetime import datetime

from sincpro_framework.data_layer.object_storage import ObjectRef, ObjectStore, StoredObject


class TableObjectStore(ObjectStore):
    """A project's own: objects in a table."""

    def __init__(self) -> None:
        self.rows: dict[str, StoredObject] = {}

    def put(
        self,
        key: str,
        data: bytes,
        content_type: str,
        metadata: Mapping[str, str],
        if_absent: bool,
        expires_at: datetime | None,
    ) -> bool:
        if if_absent and key in self.rows:
            return False
        said = ObjectRef(key=key, size=len(data), content_type=content_type, metadata=dict(metadata), expires_at=expires_at)
        self.rows[key] = StoredObject(data=data, ref=said)
        return True

    def get(self, key: str) -> StoredObject | None:
        return self.rows.get(key)

    def info(self, key: str) -> ObjectRef | None:
        return self.rows[key].ref if key in self.rows else None

    def delete(self, key: str) -> None:
        self.rows.pop(key, None)

    def keys(self, prefix: str) -> Iterator[str]:
        return (key for key in sorted(self.rows) if key.startswith(prefix))


own = ObjectStorage(TableObjectStore())
own.put("a.txt", b"hello", "text/plain")
assert own.get("a.txt") == b"hello"
```

### Making it yours

```python
from sincpro_framework.context.adapters.stores import InMemoryContexts

audited = ObjectStorage(InMemoryObjectStore(), "the-service-secret", context_store=InMemoryContexts())
share = audited.publish("contracts/7.pdf", metadata={"for_user": "ana"})

opened = audited.check(share.id, Access.READ)
assert opened.metadata["for_user"] == "ana"          # the entrypoint judges it by its own rule
```
