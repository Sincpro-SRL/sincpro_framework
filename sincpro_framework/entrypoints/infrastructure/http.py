"""What the HTTP entrypoints read off a request's headers — the context the caller carried —,
how a discovery document is tagged for a client to revalidate it, the files a record holds
served by their links, the public ones served for good, and an upload taken by its publication's
id. The wire only: what is public, what an upload may be and what is refused is decided by
`ObjectStorage`'s services."""

import hashlib
import json
import re
import tempfile
import unicodedata
from collections.abc import Callable, Generator, Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, BinaryIO, Literal, cast
from urllib.parse import quote

from sincpro_framework.context import context_propagation
from sincpro_framework.ddd.stored_file import linking

if TYPE_CHECKING:
    from sincpro_framework.data_layer.object_storage import ObjectStorage


def merge_http_context(headers: Mapping[str, str]) -> dict[str, Any]:
    """Fold transport headers into the framework context without touching DTO params.

        merge_http_context({"X-Correlation-Id": "c-1", "Baggage": "tenant_id=acme",
                            "traceparent": "00-4bf9...-01"})
        ->  {"tenant_id": "acme", "correlation_id": "c-1",
             "carrier": {"traceparent": "00-4bf9...-01"}}

    1. The context the caller carried — `baggage`, `sincpro-context` (what a frontend sends
       back), the identity headers (body context, merged later, still wins).
    2. carrier.traceparent from the W3C header, for OTel parent adoption.
    3. Final: a context dict handle_payload treats as inherited; empty becomes {}.
    """
    lowered = {key.lower(): value for key, value in headers.items()}
    merged: dict[str, Any] = context_propagation.extract(lowered)
    traceparent = lowered.get("traceparent")
    if traceparent:
        merged["carrier"] = {"traceparent": traceparent}
    return merged


def document_tag(document: Mapping[str, Any]) -> str:
    """The `ETag` of a discovery document: the fingerprint of its content, so every replica tags
    the same document alike with nothing shared, and a client holding it is answered `304`.

        document_tag({"openapi": "3.1.0", …})    ->  '"5d41402abc4b2a76…"'

    A model that changes changes its version (`x-sincpro.version`) and so the document's tag.
    """
    written = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str)
    return f'"{hashlib.sha256(written.encode()).hexdigest()}"'


def _problem(
    status: int, title: str, detail: str, extra: Mapping[str, Any] | None = None
) -> Any:
    """An RFC 9457 problem, as every refusal of these routes is answered — `extra` its members
    of their own (`reason`)."""
    from starlette.responses import JSONResponse

    return JSONResponse(
        {
            "type": "about:blank",
            "title": title,
            "status": status,
            "detail": detail,
            **(extra or {}),
        },
        status_code=status,
        media_type="application/problem+json",
    )


def contract_route(path: str, contract: Callable[[str], tuple[bytes, str] | None]) -> Any:
    """`GET {path}/{alias}.json` as a Starlette route: the client contract of the bounded context
    a gateway publishes as `alias` — the bytes its export writes —, tagged by its version, `304`
    to a client that holds it.

        contract_route("/client-contract", partial(contract_of, gateway))
        GET /client-contract/billing.json                          ->  200, ETag: "9b1c…"
        GET /client-contract/billing.json  If-None-Match: "9b1c…"  ->  304
        GET /client-contract/nowhere.json                          ->  404, a problem

    1. `contract(alias)` per request — so a use case registered while it runs, or a model an
       extension changed, is served at once —; `None`, an alias it does not serve, is a 404.
    2. The tag the client holds answered `304`.
    Final: the bytes, as JSON, with their `ETag`.
    """
    # Imported when asked: an HTTP gateway is an extra; this module is read by every entrypoint.
    from starlette.responses import Response
    from starlette.routing import Route

    async def served(request: Any) -> Any:
        """The contract of the alias the path names."""
        alias = request.path_params["alias"]
        found = contract(alias)
        if found is None:
            return _problem(404, "Not Found", f"no client contract for {alias!r}")
        body, version = found
        tag = f'"{version}"'
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers={"ETag": tag})
        return Response(body, media_type="application/json", headers={"ETag": tag})

    return Route(f"{path.rstrip('/')}/{{alias}}.json", served, methods=["GET"])


def disposition(kind: str, name: str) -> str:
    """A `Content-Disposition` that keeps a file's name in any language: in ASCII, its accents
    dropped, for old clients, and whole in UTF-8 (RFC 6266) for the rest.

        disposition("attachment", "Órgano ñ.jpg")
        ->  attachment; filename="Organo n.jpg"; filename*=UTF-8''%C3%93rgano%20%C3%B1.jpg
    """
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    plain = plain.replace('"', "").replace("\\", "")
    return f"{kind}; filename=\"{plain or 'file'}\"; filename*=UTF-8''{quote(name)}"


def files_route(path: str, storage: "ObjectStorage") -> Any:
    """`GET {path}/{token}` as a Starlette route: the object a link names (`ObjectStorage.link`),
    to see it — or to save it, with `?download`.

        GET /files/cGhvdG9z….1763600400.Zk3…             ->  200, image/jpeg, inline; filename*=…
        GET /files/cGhvdG9z….1763600400.Zk3…?download    ->  200, attachment; filename*=…
        GET /files/<a link that ended>                   ->  410, a problem
        GET /files/<a link not made here>                ->  404, a problem

    1. The link opened (`linked`): ended is a 410, forged a 404 — nothing else is told.
    2. A store that serves its bytes itself (`direct`) is a redirect to it.
    3. Else the bytes, a part at a time, with their type, their size, the name they were sent
       with, and a private cache until the link ends — the same link is the same object.
    Final: an object gone from the store is a 404.
    """
    from starlette.responses import RedirectResponse, StreamingResponse
    from starlette.routing import Route

    from sincpro_framework.data_layer.object_storage import (
        ObjectNotFound,
        PublicationRefused,
        Refusal,
    )

    async def served(request: Any) -> Any:
        """The object the path's link names."""
        try:
            linked = storage.linked(request.path_params["token"])
        except PublicationRefused as refused:
            if refused.reason is Refusal.EXPIRED:
                return _problem(410, "Gone", "the link has ended: read the record again")
            return _problem(404, "Not Found", "no file at this link")
        url = storage.direct(linked.key)
        if url:
            return RedirectResponse(url, status_code=307)
        try:
            streamed = storage.stream(linked.key)
        except ObjectNotFound:
            return _problem(404, "Not Found", "the file is no longer stored")
        ref = streamed.ref
        name = ref.metadata.get("filename") or ref.key.rsplit("/", 1)[-1]
        kind = "attachment" if "download" in request.query_params else "inline"
        left = max(0, int((linked.ends_at - datetime.now(UTC)).total_seconds()))
        return StreamingResponse(
            streamed.chunks(),
            media_type=ref.content_type,
            headers={
                "Content-Length": str(ref.size),
                "Content-Disposition": disposition(kind, name),
                "Cache-Control": f"private, max-age={left}",
            },
        )

    return Route(f"{path.rstrip('/')}/{{token}}", served, methods=["GET"])


UPLOAD_SPOOL_BYTES = 1024 * 1024
"""An upload's body kept in memory up to one mebibyte, on disk past it — as Starlette does with a
multipart file."""

PUBLIC_MAX_AGE = timedelta(days=365)
"""How long a client and a CDN keep a public object: a year, the most RFC 9111 advises."""

_RANGE = re.compile(r"bytes=(\d*)-(\d*)")


def _byte_range(header: str | None, size: int) -> tuple[int, int] | None | Literal[False]:
    """The one range a `Range: bytes=…` header asks of `size` bytes, as `(first, last)`; `None`
    to answer the whole (no header, several ranges, a form not read — RFC 9110 §14.2 lets a
    server ignore it); `False` when it asks past the end (`416`)."""
    found = _RANGE.fullmatch((header or "").strip())
    if found is None or found.group(1) == found.group(2) == "":
        return None
    first, last = found.group(1), found.group(2)
    if first == "":
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size or start > end:
        return False
    return start, end


def _part(stream: Any, start: int, length: int) -> Generator[bytes, None, None]:
    """`length` bytes of `stream` from `start`, a part at a time — closed when they end."""
    try:
        if start:
            stream.seek(start)
        while length > 0 and (read := stream.read(min(length, 64 * 1024))):
            length -= len(read)
            yield read
    finally:
        stream.close()


def public_route(
    path: str, storage: "ObjectStorage", max_age: timedelta = PUBLIC_MAX_AGE
) -> Any:
    """`GET`/`HEAD {path}/{key}` as a Starlette route: an object anybody may read
    (`ObjectStorage.stream_public`), cached for good — for a disk with no CDN, or as a CDN's
    origin.

        GET /media/public/organs/01a1e.jpg            ->  200, ETag, Cache-Control: public, immutable
        GET … If-None-Match: <its ETag>               ->  304
        GET … Range: bytes=0-1023                     ->  206, Content-Range: bytes 0-1023/2481203
        GET … Range: bytes=9999999-                   ->  416
        GET /media/receipts/7.pdf                     ->  404, as for /media/public/../receipts/7.pdf

    1. The object, when its key is public — anything else a 404, telling nothing more.
    2. Its `ETag` from its key, size and time it was put: unchanged, a `304`.
    3. One range, when the store's stream can seek: a `206` of it, a `416` past the end.
    Final: the whole, a part at a time.
    """
    from starlette.responses import Response, StreamingResponse
    from starlette.routing import Route

    from sincpro_framework.data_layer.object_storage import ObjectNotFound

    seconds = int(max_age.total_seconds())

    async def served(request: Any) -> Any:
        """The public object the path names."""
        try:
            streamed = storage.stream_public(request.path_params["key"])
        except ObjectNotFound:
            return _problem(404, "Not Found", "no public file here")
        ref = streamed.ref
        version = f"{ref.key}|{ref.size}|{ref.modified_at}".encode()
        tag = f'"{hashlib.sha256(version).hexdigest()[:32]}"'
        headers = {
            "ETag": tag,
            "Cache-Control": f"public, max-age={seconds}, immutable",
            "Accept-Ranges": "bytes" if streamed.seekable() else "none",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": disposition(
                "inline", ref.metadata.get("filename") or ref.key.rsplit("/", 1)[-1]
            ),
        }
        if request.headers.get("if-none-match") == tag:
            streamed.close()
            return Response(status_code=304, headers=headers)
        seekable = streamed.seekable()
        wanted = _byte_range(request.headers.get("range"), ref.size) if seekable else None
        if wanted is False:
            streamed.close()
            past = _problem(416, "Range Not Satisfiable", "the range asked is past the end")
            past.headers["Content-Range"] = f"bytes */{ref.size}"
            return past
        start, end = wanted if wanted is not None else (0, ref.size - 1)
        headers["Content-Length"] = str(end - start + 1)
        status = 200 if wanted is None else 206
        if wanted is not None:
            headers["Content-Range"] = f"bytes {start}-{end}/{ref.size}"
        if request.method == "HEAD":
            streamed.close()
            return Response(status_code=status, headers=headers, media_type=ref.content_type)
        return StreamingResponse(
            _part(streamed, start, end - start + 1),
            status_code=status,
            media_type=ref.content_type,
            headers=headers,
        )

    return Route(f"{path.rstrip('/')}/{{key:path}}", served, methods=["GET", "HEAD"])


def upload_route(path: str, storage: "ObjectStorage") -> Any:
    """`PUT {path}/uploads/{id}` as a Starlette route: the request's body stored under the key
    the publication `id` opens to write (`ObjectStorage.upload`) — the same request a client
    sends to a bucket's presigned URL (`direct(key, Access.WRITE)`), so its code is one.

        PUT /files/uploads/0b9c….Zk3   Content-Type: application/pdf   <the bytes>
        ->  201 {"key": "inbox/scan.pdf", "size": 48213, "content_type": "application/pdf"}
        ->  413 {"reason": "too_large", …} · 422 {"reason": "type_not_allowed", "found": …}
        ->  410 the publication ended or was used · 404 one not made here

    1. The publication opens to write — nothing spent — and says how many bytes it takes.
    2. The body read to a spooled file — in memory up to `UPLOAD_SPOOL_BYTES`, then on disk —
       and refused `413` the moment it passes them, before the rest is read.
    Final: `upload` judges and stores it, on a worker thread; what it refuses is the answer.
    """
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from sincpro_framework.data_layer.object_storage import (
        Access,
        FileRefusal,
        FileRefused,
        PublicationRefused,
        Refusal,
    )

    def refused_publication(refused: PublicationRefused) -> Any:
        if refused.reason in (Refusal.EXPIRED, Refusal.USED_UP):
            return _problem(410, "Gone", "the upload link has ended or was used")
        return _problem(404, "Not Found", "no upload at this link")

    async def received(request: Any) -> Any:
        """The body, stored when the publication takes it."""
        id = request.path_params["id"]
        try:
            limit = storage.check(id, Access.WRITE).max_bytes
        except PublicationRefused as refused:
            return refused_publication(refused)
        with tempfile.SpooledTemporaryFile(max_size=UPLOAD_SPOOL_BYTES) as body:
            read = 0
            async for chunk in request.stream():
                read += len(chunk)
                if limit is not None and read > limit:
                    return _problem(
                        413,
                        "Content Too Large",
                        f"a file is taken up to {limit} bytes",
                        {"reason": FileRefusal.TOO_LARGE.value},
                    )
                body.write(chunk)
            body.seek(0)
            try:
                ref = await run_in_threadpool(
                    storage.upload,
                    id,
                    cast(BinaryIO, body),
                    request.headers.get("content-type"),
                )
            except PublicationRefused as refused:
                return refused_publication(refused)
            except FileRefused as refused:
                status = 413 if refused.reason is FileRefusal.TOO_LARGE else 422
                title = "Content Too Large" if status == 413 else "Unprocessable Content"
                said = {"reason": refused.reason.value}
                if refused.found is not None:
                    said["found"] = refused.found.value
                return _problem(status, title, str(refused), said)
        return JSONResponse(
            {"key": ref.key, "size": ref.size, "content_type": ref.content_type},
            status_code=201,
        )

    return Route(f"{path.rstrip('/')}/uploads/{{id}}", received, methods=["PUT"])


class FileLinks:
    """An ASGI middleware: inside each HTTP request, every record answer writes each
    `StoredFile` and `Rendition` with its link — `{root_path}{path}/{token}`, the route `files_route` serves
    — or, for a public one, its URL for good (`ObjectStorage.public_url`): the CDN's, else
    `{root_path}{public_path}/{key}`, the route `public_route` serves.

        app.add_middleware(FileLinks, path="/files", storage=storage, public_path="/media")
        GET /v1/organs/7    ->  {"photo": {"name": "directorio.jpg", …, "url": "/files/cGhv…"}}
                                {"logo": {…, "url": "https://cdn.acme.bo/public/logo.png"}}

    Context: the link is the answer's — whoever may read the record may see its file — and is
    made while the answer is written, after the use case ran; `linking` carries it there.
    """

    def __init__(
        self, app: Any, path: str, storage: "ObjectStorage", public_path: str | None = None
    ) -> None:
        """`app` the ASGI app it wraps; `path` where `files_route` is mounted; `storage` whose
        secret signs the links; `public_path` where `public_route` is, when it is."""
        self.app = app
        self.path = path.rstrip("/")
        self.storage = storage
        self.public_path = public_path

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        root = scope.get("root_path", "")
        base = f"{root}{self.path}"
        public = f"{root}{self.public_path}" if self.public_path else ""

        def link(key: str) -> str:
            return self.storage.public_url(key, public) or f"{base}/{self.storage.link(key)}"

        with linking(link):
            await self.app(scope, receive, send)
