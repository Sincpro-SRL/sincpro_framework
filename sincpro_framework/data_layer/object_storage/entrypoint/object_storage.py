"""`ObjectStorage`: the facade a use case stores objects with, and publishes them by an id — injected as
any adapter, over any `ObjectStore`. It decides nothing: each call goes to the service of its use
case.

    billing.add_dependency("storage", ObjectStorage(S3CompatibleObjectStore("documents", client), secret))

    self.storage.put("exports/invoices.csv", data)                    ->  ObjectRef(content_type="text/csv", …)
    self.storage.get("exports/invoices.csv")                          ->  b"...", whole, to process
    self.storage.stream("exports/invoices.csv")                       ->  ObjectStream, by parts, to pass on
    self.storage.direct("exports/invoices.csv", Access.READ, timedelta(minutes=1))
        ->  the storage's own URL, or None when the bytes go through the service
    self.storage.fetch("https://cdn.acme.bo/scan.pdf", "inbox/scan.pdf", max_bytes=50 * MB)
        ->  ObjectRef: a URL's bytes streamed into the store, within the bounds given
    published = self.storage.publish("exports/invoices.csv", Access.READ, timedelta(hours=1), max_uses=1)
    published.id                                                      what an entrypoint puts in its URL

    self.storage.check(id, Access.READ)     ->  Publication, nothing spent: a preview, a HEAD
    self.storage.redeem(id, Access.READ)    ->  Publication, one use spent — then open(published.key)
    self.storage.revoke(id)                     closed before its time

    self.storage.link("photos/01a1….jpg")   ->  "cGhvdG9z….1763600400.Zk3…": its key and end, signed

    ObjectStorage(store, secret, images=PillowImages())
    self.storage.put_image("photos/01a1e.jpg", data, "Directorio.jpg")
        ->  ImagePut(original, renditions={"thumb": …, "view": …}): the original as it came, and
            each size re-encoded beside it — ImageRefused, nothing stored, when it is no picture
    self.storage.linked(token)              ->  Linked(key, ends_at), nothing saved nor spent

    ticket = self.storage.publish(key, Access.WRITE, timedelta(minutes=5), max_uses=1,
                                  then=Grant(access=Access.READ, expires_in=timedelta(hours=1), max_uses=1))
        one id: the client uploads with it once, then a use case claims the object with it once
    self.storage.publish(key, Access.WRITE, ..., types=[FileType.PDF], max_bytes=10 * MB)
    self.storage.upload(ticket.id, body)    ->  ObjectRef — FileRefused, nothing stored, when it
                                                is not a PDF or passes 10 MB (by its bytes)
    self.storage.validate(key, [FileType.PDF], 10 * MB)   ->  FileType.PDF, of one already stored

    ObjectStorage(store, secret, public_prefix="public/", public_base_url="https://cdn.acme.bo")
    self.storage.public_url("public/logo.png")   ->  "https://cdn.acme.bo/public/logo.png", for good

Context: a publication is the mechanism, never a URL — how long, how many uses, to read or to
write, and what the publisher said of it (`metadata`). The entrypoint that exposes it builds its
URL from the id, and asks `redeem` when the id comes back.

    objects        Objects          put, find, exists, delete, keys — what is stored
    contents       Contents         open, get, take — the bytes whole, to process them
    transfers      Transfers        stream, direct, fetch — the bytes passed on without holding them
    ids            PublicationIds   the id, signed with the secret
    publications   Publications     publish, check, redeem, revoke — in the context's store
    links          ObjectLinks      link, linked — signed with the secret, saved nowhere
    images         Images           put_image — with the project's `ImageProcessor`, when given
    uploads        Uploads          upload, validate — a file taken only when it is what was allowed
    public         PublicObjects    public_url, stream_public — the objects anybody reads, under one prefix

Each is an attribute a project reads or replaces — a subclass of its own, a store of its own —
and `store` is the `ObjectStore` itself, for what only its technology offers.
"""

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, BinaryIO

from sincpro_framework.context import ContextStore
from sincpro_framework.data_layer.object_storage.domain.file_types import FileType
from sincpro_framework.data_layer.object_storage.domain.images import (
    SIZES,
    ImageProcessor,
    ImagePut,
    ImageSize,
)
from sincpro_framework.data_layer.object_storage.domain.object_store import (
    Access,
    ObjectRef,
    ObjectStore,
    ObjectStream,
    StoredObject,
)
from sincpro_framework.data_layer.object_storage.domain.publication import (
    Grant,
    Publication,
)
from sincpro_framework.data_layer.object_storage.services.contents import Contents
from sincpro_framework.data_layer.object_storage.services.ids import PublicationIds
from sincpro_framework.data_layer.object_storage.services.images import (
    MAX_IMAGE_BYTES,
    Images,
)
from sincpro_framework.data_layer.object_storage.services.links import Linked, ObjectLinks
from sincpro_framework.data_layer.object_storage.services.objects import Objects
from sincpro_framework.data_layer.object_storage.services.public_objects import (
    PublicObjects,
)
from sincpro_framework.data_layer.object_storage.services.publications import (
    Publications,
)
from sincpro_framework.data_layer.object_storage.services.transfers import (
    FETCH_TIMEOUT,
    Transfers,
)
from sincpro_framework.data_layer.object_storage.services.uploads import Uploads
from sincpro_framework.exceptions import ProgrammingError


class ObjectStorage:
    """Objects on one `ObjectStore`, and publications of them by id."""

    def __init__(
        self,
        store: ObjectStore,
        secret: str | bytes | None = None,
        context_store: ContextStore | None = None,
        now: Callable[[], datetime] = partial(datetime.now, UTC),
        images: ImageProcessor | None = None,
        public_prefix: str | None = None,
        public_base_url: str | None = None,
    ) -> None:
        """`store` holds the bytes; `secret` signs every publication's id and every link — the
        same on every replica; `context_store` is where publications and claims are saved, else
        the context's store in play when each call runs; `now` the clock objects and
        publications expire by; `images` what reads and encodes a picture (`PillowImages`), for
        `put_image`; `public_prefix` the folder anybody may read (`"public/"`), at
        `public_base_url` — the bucket's or the CDN's — else where the gateway serves it."""
        self.store = store
        self.objects: Objects = Objects(store, now)
        self.contents: Contents = Contents(store, context_store, now)
        self.transfers: Transfers = Transfers(store, now, self.objects)
        self.ids: PublicationIds = PublicationIds(secret)
        self.publications: Publications = Publications(self.ids, context_store, now)
        self.links: ObjectLinks = ObjectLinks(self.ids.secret, now)
        self.images: Images | None = None if images is None else Images(self.objects, images)
        self.uploads: Uploads = Uploads(self.objects, self.transfers, self.publications)
        self.public: PublicObjects = PublicObjects(
            self.transfers, public_prefix, public_base_url
        )

    def put(
        self,
        key: str,
        data: bytes | BinaryIO,
        content_type: str | None = None,
        metadata: Mapping[str, str] | None = None,
        if_absent: bool = False,
        expires_in: timedelta | None = None,
        **options: Any,
    ) -> ObjectRef:
        """Store `data` under `key`, until `expires_in` when given — see `Objects.put`."""
        return self.objects.put(
            key, data, content_type, metadata, if_absent, expires_in, **options
        )

    def open(self, key: str, **options: Any) -> StoredObject:
        """The bytes under `key` and what they are, in one read — `ObjectNotFound` when there
        are none, or they expired."""
        return self.contents.open(key, **options)

    def get(self, key: str, **options: Any) -> bytes:
        """The bytes under `key` — `ObjectNotFound` when there are none, or they expired."""
        return self.contents.get(key, **options)

    def take(self, key: str, **options: Any) -> StoredObject:
        """The object under `key`, deleted as it is read — once, on any replica; the rest
        `ObjectNotFound`."""
        return self.contents.take(key, **options)

    def stream(self, key: str, **options: Any) -> ObjectStream:
        """The object under `key` to read by parts, one in memory at a time — `ObjectNotFound`
        when there is none, or it expired."""
        return self.transfers.stream(key, **options)

    def direct(
        self,
        key: str,
        access: Access = Access.READ,
        expires_in: timedelta = timedelta(minutes=1),
        **options: Any,
    ) -> str | None:
        """A URL the storage itself serves `key` at, to `access` it, for `expires_in` — `None`
        when the store cannot, and the bytes go through the service (`stream`)."""
        return self.transfers.direct(key, access, expires_in, **options)

    def fetch(
        self,
        url: str,
        key: str,
        content_type: str | None = None,
        metadata: Mapping[str, str] | None = None,
        expires_in: timedelta | None = None,
        max_bytes: int | None = None,
        timeout: timedelta = FETCH_TIMEOUT,
        follow_redirects: bool = False,
        allowed_hosts: Collection[str] | None = None,
        schemes: Collection[str] | None = None,
        headers: Mapping[str, str] | None = None,
        **options: Any,
    ) -> ObjectRef:
        """The bytes of `url` stored under `key`, a part at a time — refused past `max_bytes`,
        `timeout` in all, a redirect unless `follow_redirects`, a host not in `allowed_hosts`
        when given; nothing stored when refused — see `Transfers.fetch`."""
        return self.transfers.fetch(
            url,
            key,
            content_type,
            metadata,
            expires_in,
            max_bytes,
            timeout,
            follow_redirects,
            allowed_hosts,
            schemes,
            headers,
            **options,
        )

    def find(self, key: str, **options: Any) -> ObjectRef | None:
        """What is stored under `key`, without its bytes — `None` when nothing is, or it
        expired."""
        return self.objects.find(key, **options)

    def exists(self, key: str, **options: Any) -> bool:
        """Whether an object is stored under `key`."""
        return self.objects.exists(key, **options)

    def delete(self, key: str, **options: Any) -> None:
        """Drop what is under `key`; nothing there is not an error."""
        self.objects.delete(key, **options)

    def keys(self, prefix: str = "", **options: Any) -> Iterator[str]:
        """Every key that starts with `prefix`."""
        return self.objects.keys(prefix, **options)

    def publish(
        self,
        key: str,
        access: Access = Access.READ,
        expires_in: timedelta = timedelta(hours=1),
        max_uses: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        then: Grant | None = None,
        types: Collection[FileType] = (),
        max_bytes: int | None = None,
    ) -> Publication:
        """Make the object under `key` reachable by an id, to `access` it, for `expires_in`,
        `max_uses` times — every time with `None`, once with `1` — and, once those are spent,
        to `then` with the same id. `metadata` travels with it, for whoever checks or redeems
        it; `types` and `max_bytes` are what an `upload` with it may be."""
        return self.publications.publish(
            key, access, expires_in, max_uses, metadata or {}, then, types, max_bytes
        )

    def upload(
        self, id: str, data: bytes | BinaryIO, content_type: str | None = None
    ) -> ObjectRef:
        """`data` stored under the key the publication `id` opens to write, when it is what it
        allows — see `Uploads.upload`."""
        return self.uploads.upload(id, data, content_type)

    def validate(
        self, key: str, types: Collection[FileType] = (), max_bytes: int | None = None
    ) -> FileType | None:
        """The type of the object under `key`, when it is one of `types` and up to
        `max_bytes` — `FileRefused` otherwise; see `Uploads.validate`."""
        return self.uploads.validate(key, types, max_bytes)

    def public_url(self, key: str, served_at: str = "") -> str | None:
        """The URL a public object is read at for good — `None` for any other key; see
        `PublicObjects.url`."""
        return self.public.url(key, served_at)

    def stream_public(self, key: str) -> ObjectStream:
        """A public object, by parts — `ObjectNotFound` for any other key; see
        `PublicObjects.stream`."""
        return self.public.stream(key)

    def check(self, id: str, access: Access) -> Publication:
        """The publication `id` names, when it opens for `access` — nothing spent: what a
        preview or a HEAD asks. `PublicationRefused`, with its `reason`, when it does not — and
        `check` spends nothing, so it is also how a download used without end is let in
        without a write."""
        return self.publications.opened(id, access, spend=False)

    def redeem(self, id: str, access: Access) -> Publication:
        """The publication `id` names, with one use spent, when it opens for `access` — what the
        entrypoint asks before it serves or takes the bytes of its `key`. `PublicationRefused`,
        with its `reason`, when it does not."""
        return self.publications.opened(id, access, spend=True)

    def revoke(self, id: str) -> None:
        """Close the publication `id` names before its time; one already gone is not an error."""
        self.publications.revoke(id)

    def link(self, key: str, expires_in: timedelta = timedelta(hours=1)) -> str:
        """A link to the object under `key` that saves nothing: its key and its end, signed with
        the secret — what an answer shows many of, a picture per row. It ends between one and
        two `expires_in` from now, the same link all that window; it cannot be revoked."""
        return self.links.link(key, expires_in)

    def linked(self, token: str) -> Linked:
        """The key a link names and its end, when this service signed it and it has not ended —
        `PublicationRefused` (`FORGED`, `EXPIRED`) otherwise. Nothing is spent."""
        return self.links.linked(token)

    def put_image(
        self,
        key: str,
        data: bytes | BinaryIO,
        filename: str,
        sizes: Sequence[ImageSize] = SIZES,
        max_bytes: int = MAX_IMAGE_BYTES,
    ) -> ImagePut:
        """The picture in `data`, sent as `filename`, under `key` as it came — its type by what
        it is, its size in pixels in its metadata — and beside it each of `sizes`, re-encoded
        (oriented, without the camera's metadata, never larger). `ImageRefused`, with nothing
        stored, when it is not a picture this takes or passes `max_bytes`. A
        `ProgrammingError` when this storage was given no `images`."""
        if self.images is None:
            raise ProgrammingError(
                "put_image reads pictures: ObjectStorage(store, secret, images=PillowImages())"
            )
        return self.images.put(key, data, filename, sizes, max_bytes)
