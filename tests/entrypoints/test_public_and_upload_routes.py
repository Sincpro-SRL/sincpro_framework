"""A gateway that serves files (`FastApiGateway.app(files=storage)`): a public file answered with a
URL that never changes and served cached for good — ETag, 304, one Range — nothing outside its
prefix reached; and an upload taken by its publication's id with `PUT`, as a bucket's presigned
URL takes it, refused by what its bytes are."""

from dataclasses import dataclass
from datetime import timedelta

import pytest

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.object_storage import (
    Access,
    FileType,
    InMemoryObjectStore,
    ObjectStorage,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, EntityReads, Get, ResponseRecord, StoredFile
from sincpro_framework.entrypoints.entrypoint.decorators import rest

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
PDF = b"%PDF-1.7\n1 0 obj"


@dataclass(kw_only=True)
class Organ(Entity):
    name: str = ""
    logo: StoredFile | None = None
    statute: StoredFile | None = None


class ResponseOrgan(ResponseRecord):
    organ: Organ


class QueryGetOrgan(Get[Organ, ResponseOrgan]):
    pass


def client(base_url: str | None = None, public_path: str | None = "/media"):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway

    bus = UseFramework("site", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)
    storage = ObjectStorage(
        InMemoryObjectStore(),
        "the-service-secret",
        public_prefix="public/",
        public_base_url=base_url,
    )
    organ = Organ(
        name="Directorio",
        logo=StoredFile.of(storage.put("public/organs/logo.png", PNG)),
        statute=StoredFile.of(storage.put("statutes/7.pdf", PDF)),
    )
    repository.save(organ)
    storage.put("receipts/7.pdf", PDF)

    @bus.feature(QueryGetOrgan)
    @rest.get("/organs/{id}")
    class OrganReads(EntityReads[Organ]):
        pass

    app = FastApiGateway([bus]).app(files=storage, public_path=public_path)
    return TestClient(app), storage, organ


def test_a_public_file_is_answered_with_a_stable_url_and_a_private_one_signed():
    http, _, organ = client()

    answered = http.get(f"/site/organs/{organ.id}").json()["organ"]

    assert answered["logo"]["url"] == "/media/public/organs/logo.png"
    assert answered["statute"]["url"].startswith("/files/")


def test_with_a_cdn_the_url_is_the_cdns_and_the_gateway_needs_no_route():
    http, _, organ = client("https://cdn.acme.bo", public_path=None)

    answered = http.get(f"/site/organs/{organ.id}").json()["organ"]

    assert answered["logo"]["url"] == "https://cdn.acme.bo/public/organs/logo.png"
    assert http.get("/media/public/organs/logo.png").status_code == 404


def test_a_public_file_is_cached_for_good_and_revalidated_by_its_etag():
    http, _, _ = client()

    served = http.get("/media/public/organs/logo.png")
    again = http.get(
        "/media/public/organs/logo.png", headers={"if-none-match": served.headers["etag"]}
    )
    head = http.head("/media/public/organs/logo.png")

    assert served.status_code == 200 and served.content == PNG
    assert served.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert again.status_code == 304 and again.content == b""
    assert head.status_code == 200 and head.content == b""
    assert head.headers["content-length"] == str(len(PNG))


@pytest.mark.parametrize(
    ("asked", "status", "body", "content_range"),
    [
        ("bytes=0-7", 206, PNG[:8], f"bytes 0-7/{len(PNG)}"),
        ("bytes=1000-", 206, PNG[1000:], f"bytes 1000-{len(PNG) - 1}/{len(PNG)}"),
        ("bytes=-4", 206, PNG[-4:], f"bytes {len(PNG) - 4}-{len(PNG) - 1}/{len(PNG)}"),
        ("bytes=0-1,4-5", 200, PNG, None),
        (f"bytes={len(PNG)}-", 416, None, f"bytes */{len(PNG)}"),
    ],
)
def test_one_range_is_answered_as_a_part(asked, status, body, content_range):
    http, _, _ = client()

    served = http.get("/media/public/organs/logo.png", headers={"range": asked})

    assert served.status_code == status
    if body is not None:
        assert served.content == body
    assert served.headers.get("content-range") == content_range


@pytest.mark.parametrize(
    "path",
    [
        "/media/receipts/7.pdf",
        "/media/public/../receipts/7.pdf",
        "/media/public/%2e%2e/receipts/7.pdf",
        "/media/public/..%2freceipts/7.pdf",
        "/media/public//receipts/7.pdf",
        "/media/public/organs/missing.png",
    ],
)
def test_nothing_outside_the_public_prefix_is_served(path):
    http, _, _ = client()

    refused = http.get(path)

    assert refused.status_code == 404
    assert refused.headers["content-type"] == "application/problem+json"
    assert PDF not in refused.content


def upload_ticket(storage: ObjectStorage, max_bytes: int = 1024) -> str:
    return storage.publish(
        "inbox/scan.pdf",
        Access.WRITE,
        timedelta(minutes=5),
        max_uses=1,
        metadata={"filename": "scan.pdf"},
        types=[FileType.PDF],
        max_bytes=max_bytes,
    ).id


def test_an_upload_is_put_by_its_publication_id_and_stored_as_its_bytes_say():
    http, storage, _ = client()
    id = upload_ticket(storage)

    taken = http.put(
        f"/files/uploads/{id}", content=PDF, headers={"content-type": "text/plain"}
    )
    again = http.put(f"/files/uploads/{id}", content=PDF)

    assert taken.status_code == 201, taken.text
    assert taken.json() == {
        "key": "inbox/scan.pdf",
        "size": len(PDF),
        "content_type": "application/pdf",
    }
    assert storage.get("inbox/scan.pdf") == PDF
    assert again.status_code == 410


def test_an_upload_of_the_wrong_type_or_size_is_refused_and_its_link_still_works():
    http, storage, _ = client()
    id = upload_ticket(storage, max_bytes=64)

    wrong = http.put(f"/files/uploads/{id}", content=b"MZ\x90\x00 an executable")
    large = http.put(f"/files/uploads/{id}", content=PDF + b"x" * 128)
    taken = http.put(f"/files/uploads/{id}", content=PDF)

    assert wrong.status_code == 422
    assert wrong.headers["content-type"] == "application/problem+json"
    assert wrong.json()["kind"] == "invalid"
    assert wrong.json()["reason"] == "FILE_TYPE_NOT_ALLOWED"
    assert wrong.json()["allowed"] == ["application/pdf"]
    assert "found" not in wrong.json()
    assert large.status_code == 413
    assert (large.json()["reason"], large.json()["max_bytes"]) == ("FILE_TOO_LARGE", 64)
    assert taken.status_code == 201


def test_an_upload_link_not_made_here_is_forbidden_and_an_unknown_one_not_found():
    http, storage, _ = client()
    revoked = upload_ticket(storage)
    storage.revoke(revoked)

    forged = http.put("/files/uploads/forged.id", content=PDF)
    unknown = http.put(f"/files/uploads/{revoked}", content=PDF)

    assert (forged.status_code, forged.json()["reason"]) == (403, "PUBLICATION_FORGED")
    assert (unknown.status_code, unknown.json()["reason"]) == (404, "PUBLICATION_UNKNOWN")


def test_the_store_is_read_on_a_worker_thread_never_on_the_event_loop():
    """A bucket is network I/O: read on the event loop, one slow response would stall every
    request of the process."""
    import asyncio

    on_the_loop: list[bool] = []

    class Watched(InMemoryObjectStore):
        def stream(self, key, **options):  # type: ignore[no-untyped-def]
            try:
                asyncio.get_running_loop()
                on_the_loop.append(True)
            except RuntimeError:
                on_the_loop.append(False)
            return super().stream(key, **options)

    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway

    storage = ObjectStorage(Watched(), "the-service-secret", public_prefix="public/")
    storage.put("public/logo.png", PNG)
    storage.put("statutes/7.pdf", PDF)
    bus = UseFramework("site", log_after_execution=False)
    http = TestClient(FastApiGateway([bus]).app(files=storage))

    assert http.get("/media/public/logo.png").status_code == 200
    assert http.get(f"/files/{storage.link('statutes/7.pdf')}").status_code == 200
    assert on_the_loop == [False, False]
