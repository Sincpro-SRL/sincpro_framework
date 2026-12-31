# Files

The bytes of a file go to a store of objects, and the record says which one is its own. `ObjectStorage` puts,
reads and takes them, on a disk or in a bucket. It also gives links that end: to download once, to upload
within five minutes, or for good when the file is public.

## The problem: the contract of the customer

A sale has a contract attached. It is stored in the database, and the copy of every night grows by a gigabyte
a week. It is moved to the disk of the server, and the day there are two servers, half of the contracts are not
found. It is moved to a bucket, and the application answers the address of the file. Somebody forwards that
address, and the contract is read by whoever has it, a year later too.

The other way round is no better. The person chooses the file, it is uploaded, and the sale is not saved: the
file stays there for ever, and belongs to nobody. And what arrived as `contract.pdf` is a program.

## The engineering concept

- An **object** is a file with a key, its type and some words about it. There are no folders, and nobody
  changes a piece of one: it is written whole, as in [S3](https://aws.amazon.com/s3/).
- An address that is enough to open something is a [capability URL](https://www.w3.org/TR/capability-urls/).
  Who has it is allowed. So it cannot be guessed, it ends, and it can be taken back.
- A bucket signs such addresses itself: they are its
  [presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ShareObjectPreSignedURL.html).
- What a file is, [its first bytes say](https://mimesniff.spec.whatwg.org/), not its name. The
  [guide of OWASP](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) has the rest of
  what an upload has to prove.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A column of bytes | The file is in the row | One transaction for both. The database carries it in every copy |
| [Files of Django](https://docs.djangoproject.com/en/stable/topics/files/), with a storage behind | A field, and an adapter for the disk or the bucket | The model knows its file. Who may read its address, and until when, is of each project |
| [Active Storage](https://guides.rubyonrails.org/active_storage_overview.html) of Rails | A table of attachments, uploads from the browser, and sizes of a picture made when they are asked for | Complete. It is one way to attach, for every model |
| The presigned URLs of the bucket alone | The browser talks to the bucket | The service carries no bytes. They end by time only: neither *once* nor *no longer* |

## How Sincpro does it, and why

- **The entity says its file.** `StoredFile` is a value of the record, with the key, the name and the type. The
  record is what is asked for, and the bytes are somewhere else.
- **The store is chosen where the context is composed**: a bucket, a disk, the memory of a test, or one of the
  project. The use case is the same.
- **A link has a time, a number of uses, and what it is for.** Reading is not writing. A use is spent in one
  step, so two people with a link of one use are one who downloads and one who does not.
- **It can be taken back**, because it is stored: in the section `objects` of the
  [context's store](../core/context.md#store-sections). A link that has nothing stored exists too: its end is
  signed in it.
- **An upload is judged by its bytes, before it is stored.** The type, and the size. What is refused spends no
  use, so the person tries again.
- **A picture has its sizes made once**, when it arrives, and a listing downloads the small one.
- **What is public is so by its key.** Only what is under the public prefix has an address with no end.

```mermaid
sequenceDiagram
    participant Person
    participant Service
    participant Storage as ObjectStorage
    Person->>Service: I want to attach a contract
    Service->>Storage: publish("inbox/contract.pdf", WRITE, 5 minutes, once, and then READ)
    Service-->>Person: an address to upload to
    Person->>Storage: the file: is it a PDF, of less than 10 MB?
    Person->>Service: save the sale, with this file
    Service->>Storage: take: read, and deleted from the inbox
    Service->>Storage: put("contracts/7.pdf")
    Note over Storage: what nobody confirmed ends in an hour
```

An upload and the record it is for end at different moments. In the inbox, with `expires_in`, a file that
nobody confirmed deletes itself. The one that is confirmed is moved when the record is saved.

## Executable example

### Objects by key

```python
from datetime import timedelta

from sincpro_framework.data_layer.object_storage import ObjectAlreadyExists, ObjectStorage
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore

storage = ObjectStorage(InMemoryObjectStore(), "the-service-secret")

stored = storage.put("exports/invoices.csv", b"number,total\nF-1,100\n", "text/csv", {"filename": "invoices.csv"})
assert (stored.size, stored.metadata) == (21, {"filename": "invoices.csv"})

assert storage.get("exports/invoices.csv").startswith(b"number")
opened = storage.open("exports/invoices.csv")                # the bytes and what they are, in one read
assert (opened.ref.content_type, opened.ref.metadata["filename"]) == ("text/csv", "invoices.csv")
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
    metadata={"filename": "invoices.csv"},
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
    metadata={"filename": "Invoice 7.pdf"},
    types=[FileType.PDF, FileType.PNG, FileType.JPEG],    # what the upload may be
    max_bytes=10 * 1024 * 1024,                           # and how large
)
try:
    storage.upload(ticket.id, b"MZ\x90\x00 an executable", "application/pdf")
except FileRefused as refused:
    assert refused.reason is FileRefusal.TYPE_NOT_ALLOWED  # nothing stored, the use not spent
stored = storage.upload(ticket.id, io.BytesIO(b"%PDF-1.7 ..."), "text/plain")
assert stored.content_type == "application/pdf"            # what its bytes say
assert stored.metadata == {"filename": "Invoice 7.pdf"}
```

A bucket that received the file by itself is asked afterwards:

```python
storage.put("inbox/direct.pdf", b"%PDF-1.7 ...")                          # as the bucket took it
assert storage.validate("inbox/direct.pdf", [FileType.PDF], 10 * 1024 * 1024) is FileType.PDF
```

And a refusal is told on every wire:

```python
from sincpro_framework import problem_of

refused = problem_of(FileRefused(FileRefusal.TOO_LARGE, "a file is taken up to 8 bytes", max_bytes=8))
assert (refused.status, refused.reason, refused.extensions) == (413, "FILE_TOO_LARGE", {"max_bytes": 8})
```

### A record that holds a file

```python
from dataclasses import dataclass

from sincpro_framework.ddd import Entity, Presentation, ResponseRecord, StoredFile, Widget, linking


@dataclass(kw_only=True)
class Office(Entity):
    name: str = ""
    photo: StoredFile | None = None

    presentation = Presentation["Office"](widgets=lambda o: {o.photo: Widget.IMAGE})


class ResponseOffice(ResponseRecord):
    office: Office


photo = StoredFile.of(storage.put("photos/01a1e.jpg", b"\xff\xd8", metadata={"filename": "North office.jpg"}))
assert (photo.name, photo.content_type) == ("North office.jpg", "image/jpeg")
```

A picture, with the sizes that a screen asks for:

```python
import io

from PIL import Image

from sincpro_framework.data_layer.object_storage import ImageRefusal, ImageRefused
from sincpro_framework.data_layer.object_storage.adapters.pillow_images import PillowImages

pictures = ObjectStorage(InMemoryObjectStore(), "the-service-secret", images=PillowImages())
camera = io.BytesIO()
Image.new("RGB", (4032, 3024), "navy").save(camera, "JPEG")

put = pictures.put_image("photos/01a1f.jpg", camera.getvalue(), "Main office.jpg")
main_office = StoredFile.of(*put)                     # the original, and its renditions
assert (main_office.width, main_office.rendition("thumb").width) == (4032, 320)
assert main_office.keys == ["photos/01a1f.jpg", "photos/01a1f@thumb.webp", "photos/01a1f@view.webp"]

try:
    pictures.put_image("photos/statute.jpg", b"%PDF-1.7", "statute.jpg")
except ImageRefused as refused:
    assert refused.reason is ImageRefusal.NOT_AN_IMAGE    # and nothing was stored
assert not pictures.exists("photos/statute.jpg")
```

A link that stores nothing, and the answer that carries one for each file:

```python
token = storage.link(photo.key, timedelta(hours=1))
assert storage.linked(token).key == "photos/01a1e.jpg"     # PublicationRefused once it ended
```

```python
answer = ResponseOffice(office=Office(name="North", photo=photo))
with linking(lambda key: f"/files/{storage.link(key)}"):
    written = answer.model_dump(mode="json")["office"]["photo"]
assert written["name"] == "North office.jpg" and written["url"].startswith("/files/")
assert "url" not in answer.model_dump(mode="json")["office"]["photo"]     # outside, no link

with linking(lambda key: f"/files/{storage.link(key)}"):
    shown = ResponseOffice(office=Office(photo=main_office)).model_dump(mode="json")["office"]["photo"]
assert [one["name"] for one in shown["renditions"]] == ["thumb", "view"]   # each with its url
```

### Public files: a URL for good

```python
from sincpro_framework.data_layer.object_storage import ObjectNotFound

site = ObjectStorage(
    InMemoryObjectStore(),
    "the-service-secret",
    public_prefix="public/",                       # a folder: "public" would open "publicity/"
    public_base_url="https://cdn.acme.example",         # the bucket's or the CDN's
)
site.put("public/offices/logo.png", b"\x89PNG\r\n\x1a\n")
assert site.public_url("public/offices/logo.png") == "https://cdn.acme.example/public/offices/logo.png"
assert site.public_url("receipts/7.pdf") is None                  # private: signed, as always
try:
    site.stream_public("public/../receipts/7.pdf")                # never outside the prefix
except ObjectNotFound:
    pass
```

### The routes, by hand

[`RestGateway(…).app(files=storage)`](../entrypoints/rest.md) serves the links, the public files and the
uploads. A host of the project does it with a few lines:

```python
from collections.abc import Iterator
from typing import BinaryIO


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
url = f"https://api.acme.example/files/{link.id}"          # what the caller is handed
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

One of the project is five methods:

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

### A rule of the project's own

What is written with the publication comes back with it, for the entrypoint to judge:

```python
from sincpro_framework.context.adapters.stores import InMemoryContexts

audited = ObjectStorage(InMemoryObjectStore(), "the-service-secret", context_store=InMemoryContexts())
share = audited.publish("contracts/7.pdf", metadata={"for_user": "ana"})

opened = audited.check(share.id, Access.READ)
assert opened.metadata["for_user"] == "ana"          # the entrypoint judges it by its own rule
```

## Reference

### `ObjectStorage(store, secret)`

| Operation | |
|---|---|
| `put(key, data, content_type, metadata, if_absent, expires_in)` | Stores bytes or a file. With `if_absent`, `ObjectAlreadyExists` when somebody came first |
| `get(key)`, `open(key)`, `stream(key)` | The bytes; the bytes with what they are; by parts, one in memory at a time |
| `take(key)` | Read and deleted: one caller of many gets it |
| `find(key)`, `exists(key)`, `keys(prefix)`, `delete(key)` | What it is with no bytes, whether it is there, which ones there are, and gone |
| `fetch(url, key, max_bytes)` | What an address answers, into the store. Nothing of it stays when it is refused |
| `put_image(key, data, filename, sizes, max_bytes)` | The original and its sizes: 320 and 1280 pixels, when none is said. It needs `images=PillowImages()`, extra `[images]` |
| `upload(id, data)`, `validate(key, types, max_bytes)` | What arrives by a publication, judged; and what a bucket received by itself |

### Links

| Operation | Ends | Can be taken back |
|---|---|---|
| `publish(key, access, expires_in, max_uses, metadata, then, types, max_bytes)` | By time, and by uses: an hour, and any number | `revoke(id)` |
| `link(key, expires_in)`, read with `linked(token)` | By time | No: nothing is stored |
| `direct(key, access, expires_in)` | By time. It is the bucket's own; `None` when the store has none | No |
| `public_url(key)`, read with `stream_public(key)` | Never. `None` for what is not public | By deleting the file |

`check(id, access)` looks at a publication and spends nothing. `redeem(id, access)` spends a use.

### The stores

| Store, in `object_storage.adapters` | |
|---|---|
| `S3CompatibleObjectStore(bucket, client, prefix)`, in `s3_compatible` | S3, R2, Spaces, MinIO |
| `LocalObjectStore(folder)`, in `local` | A disk |
| `InMemoryObjectStore()`, in `in_memory` | A test |
| `ObjectStore` | The port, for one of the project |

### What is raised

| Error | Its `reason` | Over HTTP |
|---|---|---|
| `ObjectNotFound`, `ObjectAlreadyExists` | — | 404, 409 |
| `PublicationRefused` | `Refusal.UNKNOWN`, `EXPIRED`, `USED_UP`, `FORGED`, `WRONG_ACCESS` | 404; 410 for the two that ended; 403 for the two others |
| `FileRefused` | `FileRefusal.TOO_LARGE`, `TYPE_NOT_ALLOWED`, `EMPTY` | 413 for the first, 422 |
| `ImageRefused` | `ImageRefusal.NOT_AN_IMAGE`, `FORMAT_NOT_ALLOWED`, `TOO_MANY_PIXELS`, `TOO_LARGE` | 422 |
| `FetchRefused` | `FetchRefusal.TOO_LARGE`, `HOST_NOT_ALLOWED`, `SCHEME_NOT_ALLOWED`, `REDIRECTED`, `ANSWERED` | 422 |
| `FetchFailed` | The other server did not answer | 503 |

## What it does not do

- **It does not join the transaction of the database.** A file that was stored stays when the save fails. That is
  what the inbox is for.
- **It looks for no virus.** A type and a size say nothing of what is inside.
- **A link is not a permission.** Who has it, opens it. Who may ask for one is decided by a
  [use case](identity/README.md).
- **It has no list of a record's files.** That is of the record, or of its [conversation](conversations.md).

[Object storage](../../sincpro_framework/data_layer/object_storage/) ·
[Publications](../../tests/data_layer/object_storage/test_publications.py) ·
[Uploads](../../tests/data_layer/object_storage/test_uploads.py) ·
[Stores](../../tests/data_layer/object_storage/test_stores.py) · [REST gateway](../entrypoints/rest.md)
