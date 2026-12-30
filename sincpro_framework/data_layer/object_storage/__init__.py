"""ObjectStorage: objects stored by key on any store, and published by an id — for a time, for a number
of uses, to read or to write. No URL, no entrypoint, no owner: a key is the caller's, the URL the
entrypoint's, and `ObjectStorage` is injected as any adapter.

    from sincpro_framework.data_layer.object_storage import Access, ObjectStorage
    from sincpro_framework.data_layer.object_storage.adapters.s3_compatible import S3CompatibleObjectStore

    billing.add_dependency("storage", ObjectStorage(S3CompatibleObjectStore("documents", boto3_client), secret))

    self.storage.put("exports/invoices.csv", data, "text/csv")
    self.storage.get("exports/invoices.csv")           whole, to process it
    self.storage.stream("exports/invoices.csv")        by parts, to pass it on
    self.storage.fetch(url, "inbox/scan.pdf", max_bytes=50 * MB)   a URL's bytes into the store
    published = self.storage.publish("exports/invoices.csv", Access.READ, timedelta(hours=1), max_uses=1)
    self.storage.redeem(published.id, Access.READ)     the entrypoint, when the id comes back
    self.storage.link("photos/01a1….jpg")              a link saved nowhere, its end signed
    self.storage.put_image("photos/01a1e.jpg", data, "Directorio.jpg")   the original and its sizes
    self.storage.upload(ticket.id, body)               taken only when it is what the publication allows
    self.storage.validate(key, [FileType.PDF], 10 * MB)  what its first bytes say, or FileRefused
    self.storage.public_url("public/logo.png")         a URL for good — a CDN's, the gateway's

    domain/      ObjectStore (the port), ObjectRef, StoredObject, ObjectStream, Access, Publication, Grant, Refusal;
                 ImageProcessor (the port), ImageSize, ImagePut, Processed, Rendered, ImageRefusal;
                 FileType, sniff, FileRefusal;
                 ObjectNotFound, ObjectAlreadyExists, PublicationRefused, ImageRefused, FetchRefused,
                 FetchFailed, FetchRefusal, FileRefused
    adapters/    one engine each, imported from its file: `in_memory`, `local`, `s3_compatible`; and
                 `pillow_images` (the `images` extra)
    entrypoint/  ObjectStorage, the facade a project injects
"""

from sincpro_framework.data_layer.object_storage.domain.exceptions import (
    FetchFailed,
    FetchRefused,
    FileRefused,
    ImageRefused,
    ObjectAlreadyExists,
    ObjectNotFound,
    PublicationRefused,
)
from sincpro_framework.data_layer.object_storage.domain.fetch import FetchRefusal
from sincpro_framework.data_layer.object_storage.domain.file_types import (
    FileRefusal,
    FileType,
    sniff,
)
from sincpro_framework.data_layer.object_storage.domain.images import (
    ImageProcessor,
    ImagePut,
    ImageRefusal,
    ImageSize,
    Processed,
    Rendered,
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
    Refusal,
)
from sincpro_framework.data_layer.object_storage.entrypoint.object_storage import (
    ObjectStorage,
)

__all__ = [
    "Access",
    "FetchFailed",
    "FetchRefusal",
    "FetchRefused",
    "FileRefusal",
    "FileRefused",
    "FileType",
    "Grant",
    "ImageProcessor",
    "ImagePut",
    "ImageRefusal",
    "ImageRefused",
    "ImageSize",
    "ObjectAlreadyExists",
    "ObjectNotFound",
    "ObjectRef",
    "ObjectStorage",
    "ObjectStore",
    "ObjectStream",
    "Processed",
    "Publication",
    "PublicationRefused",
    "Refusal",
    "Rendered",
    "StoredObject",
    "sniff",
]
