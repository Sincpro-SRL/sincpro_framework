"""The files of `ObjectStorage` over HTTP, for the app `FastApiGateway.app(files=storage)` builds — the
routes that serve a record's file by its signed link, a public file for good, and an upload by its
publication's id, and the middleware that writes each file's `url` into a record answer.

    GET  /files/{token}           a record's file, by the link its answer carried
    GET  /media/{key}             a public file — ETag, 304, one Range, cached for good
    PUT  /files/uploads/{id}      an upload, judged by what the publication allows

Context: the wire only. What is public, what an upload may be, which link opens what — and every
refusal — are the storage's services; a refusal is raised as the storage raised it and answered
by `ProblemMiddleware` like any other failure (`problem_of`): `PUBLICATION_EXPIRED` 410,
`FILE_TOO_LARGE` 413, `FILE_TYPE_NOT_ALLOWED` 422. The store is network I/O — a bucket, Redis — so
each call to it runs on a worker thread, never on the event loop.
"""

import hashlib
import re
import tempfile
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any, BinaryIO, cast

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route

from sincpro_framework.common.serialization import disposition
from sincpro_framework.data_layer.object_storage import (
    Access,
    FileRefusal,
    FileRefused,
    ObjectStorage,
    ObjectStream,
)
from sincpro_framework.ddd.stored_file import linking

UPLOAD_SPOOL_BYTES = 1024 * 1024
"""An upload's body kept in memory up to one mebibyte, on disk past it — as Starlette does with a
multipart file."""

PUBLIC_MAX_AGE = timedelta(days=365)
"""How long a client and a CDN keep a public object: a year, the most RFC 9111 advises."""

PART_BYTES = 64 * 1024
"""How much of a range is read at a time."""

_RANGE = re.compile(r"bytes=(\d*)-(\d*)")


def _byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The one range a `Range: bytes=…` header asks of `size` bytes, as `(first, last)`; `None` to
    answer the whole — no header, several ranges, a form not read: RFC 9110 §14.2 lets a server
    ignore it. A range past the end is a `416` that names the size."""
    found = _RANGE.fullmatch((header or "").strip())
    if found is None or found.group(1) == found.group(2) == "":
        return None
    first, last = found.group(1), found.group(2)
    if first == "":
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start >= size or start > end:
        raise HTTPException(416, headers={"Content-Range": f"bytes */{size}"})
    return start, end


def _part(stream: ObjectStream, start: int, length: int) -> Generator[bytes, None, None]:
    """`length` bytes of `stream` from `start`, a part at a time — closed when they end, or when
    the client leaves."""
    try:
        if start:
            stream.seek(start)
        while length > 0 and (read := stream.read(min(length, PART_BYTES))):
            length -= len(read)
            yield read
    finally:
        stream.close()


def files_route(path: str, storage: ObjectStorage) -> Route:
    """`GET {path}/{token}`: the object a signed link names (`ObjectStorage.link`), to see it — or
    to save it, with `?download`.

        GET /files/cGhvdG9z….1763600400.Zk3…             ->  200, image/jpeg, inline; filename*=…
        GET /files/cGhvdG9z….1763600400.Zk3…?download    ->  200, attachment; filename*=…
        GET /files/<a link that ended>                   ->  410 PUBLICATION_EXPIRED
        GET /files/<a link not made here>                ->  403 PUBLICATION_FORGED

    1. The link opened (`linked`) — its signature and its end, nothing stored is asked.
    2. A store that serves its bytes itself (`direct`) is a redirect to it.
    3. Else the bytes, a part at a time, with their type, their size, the name they were sent
       with, and a private cache until the link ends — the same link is the same object.
    """

    async def served(request: Request) -> Response:
        linked = storage.linked(request.path_params["token"])
        url = await run_in_threadpool(storage.direct, linked.key)
        if url:
            return RedirectResponse(url, status_code=307)
        streamed = await run_in_threadpool(storage.stream, linked.key)
        stored = streamed.ref
        name = stored.metadata.get("filename") or stored.key.rsplit("/", 1)[-1]
        kind = "attachment" if "download" in request.query_params else "inline"
        left = max(0, int((linked.ends_at - datetime.now(UTC)).total_seconds()))
        return StreamingResponse(
            streamed.chunks(),
            media_type=stored.content_type,
            headers={
                "Content-Length": str(stored.size),
                "Content-Disposition": disposition(kind, name),
                "Cache-Control": f"private, max-age={left}",
            },
        )

    return Route(f"{path.rstrip('/')}/{{token}}", served, methods=["GET"])


def public_route(
    path: str, storage: ObjectStorage, max_age: timedelta = PUBLIC_MAX_AGE
) -> Route:
    """`GET`/`HEAD {path}/{key}`: an object anybody may read (`ObjectStorage.stream_public`),
    cached for good — for a disk with no CDN in front, or as a CDN's origin.

        GET /media/public/organs/01a1e.jpg            ->  200, ETag, Cache-Control: public, immutable
        GET … If-None-Match: <its ETag>               ->  304
        GET … Range: bytes=0-1023                     ->  206, Content-Range: bytes 0-1023/2481203
        GET … Range: bytes=9999999-                   ->  416, Content-Range: bytes */2481203
        GET /media/receipts/7.pdf                     ->  404, as for /media/public/../receipts/7.pdf

    1. The object, when its key is public — any other key is `ObjectNotFound`, telling nothing
       more.
    2. Its `ETag` from its key, its size and when it was put: unchanged, a `304`.
    3. One range, when the store's stream can seek: a `206` of it.
    Final: the whole, a part at a time; to a `HEAD`, its headers alone.
    """
    seconds = int(max_age.total_seconds())

    async def served(request: Request) -> Response:
        streamed = await run_in_threadpool(storage.stream_public, request.path_params["key"])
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
        try:
            asked = request.headers.get("range")
            wanted = _byte_range(asked, ref.size) if streamed.seekable() else None
        except HTTPException:
            streamed.close()
            raise
        start, end = wanted if wanted is not None else (0, ref.size - 1)
        headers["Content-Length"] = str(end - start + 1)
        if wanted is not None:
            headers["Content-Range"] = f"bytes {start}-{end}/{ref.size}"
        status = 200 if wanted is None else 206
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


def upload_route(path: str, storage: ObjectStorage) -> Route:
    """`PUT {path}/uploads/{id}`: the request's body stored under the key the publication `id`
    opens to write (`ObjectStorage.upload`) — the same request a client sends to a bucket's
    presigned URL (`direct(key, Access.WRITE)`), so its code is one.

        PUT /files/uploads/0b9c….Zk3   Content-Type: application/pdf   <the bytes>
        ->  201 {"key": "inbox/scan.pdf", "size": 48213, "content_type": "application/pdf"}
        ->  413 FILE_TOO_LARGE · 422 FILE_TYPE_NOT_ALLOWED, FILE_EMPTY
        ->  410 PUBLICATION_EXPIRED, PUBLICATION_USED_UP · 404 PUBLICATION_UNKNOWN

    1. The publication opens to write — nothing spent — and says how many bytes it takes.
    2. The body read to a spooled file — in memory up to `UPLOAD_SPOOL_BYTES`, then on disk —
       and refused the moment it passes them, before the rest is read.
    Final: `upload` judges and stores it; what it refuses is the answer.
    """

    async def received(request: Request) -> Response:
        id = request.path_params["id"]
        opened = await run_in_threadpool(storage.check, id, Access.WRITE)
        with tempfile.SpooledTemporaryFile(max_size=UPLOAD_SPOOL_BYTES) as body:
            read = 0
            async for chunk in request.stream():
                read += len(chunk)
                if opened.max_bytes is not None and read > opened.max_bytes:
                    raise FileRefused(
                        FileRefusal.TOO_LARGE,
                        f"a file is taken up to {opened.max_bytes} bytes",
                        max_bytes=opened.max_bytes,
                    )
                body.write(chunk)
            body.seek(0)
            stored = await run_in_threadpool(
                storage.upload, id, cast(BinaryIO, body), request.headers.get("content-type")
            )
        return JSONResponse(
            {"key": stored.key, "size": stored.size, "content_type": stored.content_type},
            status_code=201,
        )

    return Route(f"{path.rstrip('/')}/uploads/{{id}}", received, methods=["PUT"])


class FileLinks:
    """An ASGI middleware: inside each HTTP request, every record answer writes each
    `StoredFile` and `Rendition` with its link — `{root_path}{path}/{token}`, what `files_route`
    serves — or, for a public one, its URL for good (`ObjectStorage.public_url`): the CDN's, else
    `{root_path}{public_path}/{key}`, what `public_route` serves.

        app.add_middleware(FileLinks, path="/files", storage=storage, public_path="/media")
        GET /v1/organs/7    ->  {"photo": {"name": "directorio.jpg", …, "url": "/files/cGhv…"}}
                                {"logo": {…, "url": "https://cdn.acme.bo/public/logo.png"}}

    Context: the link is the answer's — whoever may read the record may see its file — and is
    made while the answer is written, after the use case ran; `linking` carries it there.
    """

    def __init__(
        self, app: Any, path: str, storage: ObjectStorage, public_path: str | None = None
    ) -> None:
        """`app` the ASGI app it wraps; `path` where `files_route` is mounted; `storage` whose
        secret signs the links; `public_path` where `public_route` is, when it is."""
        self.app = app
        self.path: str = path.rstrip("/")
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
