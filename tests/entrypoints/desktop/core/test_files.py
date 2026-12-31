"""The photo of a product: a screen uploads it, a record holds it, and the window shows it."""

import secrets
from dataclasses import dataclass
from datetime import timedelta

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from sincpro_framework import (
    BoundedContext,
    DataTransferObject,
    Feature,
    ReadOnly,
    entrypoints,
)
from sincpro_framework.data_layer.object_storage import Access, FileType, ObjectStorage
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore
from sincpro_framework.data_layer.object_storage.adapters.local import LocalObjectStore
from sincpro_framework.ddd import Entity, ResponseRecord, StoredFile
from sincpro_framework.entrypoints.desktop import DesktopApplication, desktop_folders
from sincpro_framework.exceptions import ProgrammingError

PHOTO = b"\x89PNG\r\n\x1a\n a small one"


class CommandAskForUpload(DataTransferObject):
    name: str


class ResponseAskForUpload(DataTransferObject):
    upload: str


@dataclass
class Product(Entity):
    name: str = ""
    photo: StoredFile | None = None


class QueryProduct(ReadOnly):
    name: str


class ResponseProduct(ResponseRecord):
    product: Product


def catalog(files: ObjectStorage) -> BoundedContext:
    """A bounded context whose products have a photo."""
    products = BoundedContext("catalog", log_after_execution=False)
    products.add_dependency("files", files)

    @products.feature(CommandAskForUpload)
    @entrypoints.rest.post("/uploads")
    class AskForUpload(Feature):
        files: ObjectStorage

        def execute(self, dto: CommandAskForUpload) -> ResponseAskForUpload:
            place = self.files.publish(
                f"products/{dto.name}",
                Access.WRITE,
                timedelta(minutes=5),
                max_uses=1,
                metadata={"filename": dto.name},
                types=[FileType.PNG],
            )
            return ResponseAskForUpload(upload=place.id)

    @products.feature(QueryProduct)
    @entrypoints.rest.get("/products/{name}")
    class ReadProduct(Feature):
        files: ObjectStorage

        def execute(self, dto: QueryProduct) -> ResponseProduct:
            photo = StoredFile.of(self.files.open(f"products/{dto.name}").ref)
            return ResponseProduct(product=Product(name=dto.name, photo=photo))

    return products


def test_a_photo_is_uploaded_stored_with_the_data_and_shown(tmp_path, monkeypatch):
    monkeypatch.setenv("SINCPRO_DESKTOP_DATA_FOLDER", str(tmp_path))
    folder = desktop_folders().files
    files = ObjectStorage(LocalObjectStore(folder), secrets.token_hex())
    gateway = entrypoints.RestGateway([catalog(files)])
    app = DesktopApplication(gateway=gateway, files=files).app(key="k3y")

    with TestClient(app, base_url="http://127.0.0.1", follow_redirects=False) as window:
        window.get("/start/k3y")
        asked = window.post("/api/catalog/uploads", json={"name": "piña.png"})
        place = f"/api/files/uploads/{asked.json()['upload']}"
        assert window.put(place, content=PHOTO).status_code == 201
        product = window.get("/api/catalog/products/piña.png").json()["product"]
        address = product["photo"]["url"]
        shown = window.get(address)
        window.cookies.clear()
        of_another_program = window.get(address)

    assert (shown.content, shown.headers["content-type"]) == (PHOTO, "image/png")
    assert (folder / "products/piña.png").read_bytes() == PHOTO
    assert folder == tmp_path / "files"
    assert of_another_program.status_code == 403


def test_an_application_of_the_project_serves_its_own_files():
    with pytest.raises(ProgrammingError, match="serves its own"):
        DesktopApplication(gateway=Starlette(), files=ObjectStorage(InMemoryObjectStore()))
