"""`PublicObjects`: the objects under one prefix that anybody may read, at a URL that never changes —
what a CDN caches and a prerendered page keeps for days. Every other object is read by a signed
link that ends (`ObjectLinks`).

    public = PublicObjects(transfers, "public/", "https://cdn.acme.bo")
    public.url("public/organs/01a1e.jpg")                ->  "https://cdn.acme.bo/public/organs/01a1e.jpg"
    public.url("receipts/7.pdf")                         ->  None: private, signed instead
    PublicObjects(transfers, "public/").url("public/a.jpg", "/media")   ->  "/media/public/a.jpg"
    public.stream("public/../receipts/7.pdf")            ->  ObjectNotFound: never outside the prefix

Context: in production a public object is served by the bucket or by a CDN in front of it, at its
`base_url` — Django's `custom_domain`, an ActiveStorage public service: the service is never in
the path. Without one — a disk, a development machine — the gateway serves them itself, and a CDN
may pull from it as its origin; the URL is then the gateway's path (`served_at`). The key keeps its
prefix in the URL, so the bucket and the CDN map one to one.
"""

from urllib.parse import quote

from sincpro_framework.data_layer.object_storage.domain.exceptions import ObjectNotFound
from sincpro_framework.data_layer.object_storage.domain.object_store import ObjectStream
from sincpro_framework.data_layer.object_storage.services.transfers import Transfers
from sincpro_framework.exceptions import ProgrammingError


class PublicObjects:
    """The objects under `prefix`, readable by anybody at `base_url` — none, when no prefix."""

    def __init__(
        self, transfers: Transfers, prefix: str | None = None, base_url: str | None = None
    ) -> None:
        """`prefix` ends in `/` — `"public"` would also open `publicity/`; `base_url` the
        bucket's or the CDN's, `None` when the gateway serves them."""
        if prefix is not None and (not prefix.endswith("/") or prefix == "/"):
            raise ProgrammingError(
                f"a public prefix is a folder ending in '/', like 'public/', not {prefix!r}"
            )
        self.transfers = transfers
        self.prefix = prefix
        self.base_url = base_url

    def is_public(self, key: str) -> bool:
        """Whether `key` lies under the prefix, written plainly: no empty, `.` or `..` part, no
        backslash, no control character — what a path traversal is made of."""
        if self.prefix is None or not key.startswith(self.prefix):
            return False
        parts = key.split("/")
        plain = all(part not in ("", ".", "..") for part in parts)
        return plain and "\\" not in key and key.isprintable()

    def url(self, key: str, served_at: str = "") -> str | None:
        """The URL `key` is read at for good — at `base_url`, else at `served_at`, the
        gateway's path; `None` when it is not public, or nothing serves it."""
        base = self.base_url or served_at
        if not base or not self.is_public(key):
            return None
        return f"{base.rstrip('/')}/{quote(key)}"

    def stream(self, key: str) -> ObjectStream:
        """The public object under `key`, by parts — `ObjectNotFound` for a key that is not
        public, as for one that is not there: the answer tells nothing of what lies outside.
        """
        if not self.is_public(key):
            raise ObjectNotFound(f"no public object under {key}")
        return self.transfers.stream(key)
