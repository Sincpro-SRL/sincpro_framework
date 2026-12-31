"""An import whose file was uploaded beforehand, named by its id — the command every JSON wire
publishes, since the file never travels inside it."""

from dataclasses import dataclass
from datetime import timedelta

import pytest

from sincpro_framework import BoundedContext, Preview, exceptions
from sincpro_framework.data_layer.object_storage import Access, Grant, ObjectStorage
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Entity,
    EntityImports,
    Import,
    ImportFormat,
    ImportUpload,
    ResponseImport,
)
from sincpro_framework.entrypoints.services.catalog import Catalog


@dataclass
class Course(Entity):
    title: str = ""


class CommandImportCourses(ImportUpload[Course, ResponseImport]):
    pass


class CommandLoadCourses(Import[Course, ResponseImport]):
    pass


def bus_with(repository: MemoryRepository, storage: ObjectStorage | None) -> BoundedContext:
    bus = BoundedContext("imports-uploaded", log_after_execution=False)
    bus.add_dependency("repository", repository)
    if storage is not None:
        bus.add_dependency("storage", storage)

    @bus.feature([CommandImportCourses, CommandLoadCourses])
    class CourseImports(EntityImports[Course]):
        pass

    return bus


def uploaded(storage: ObjectStorage, content: bytes) -> str:
    """The client's side: a ticket to write once, then read twice — a dry run and the import."""
    ticket = storage.publish(
        "imports/courses.csv",
        Access.WRITE,
        timedelta(minutes=5),
        max_uses=1,
        then=Grant(access=Access.READ, expires_in=timedelta(hours=1), max_uses=1),
    )
    storage.upload(ticket.id, content)
    return ticket.id


def test_an_uploaded_file_is_imported_by_its_id_and_a_dry_run_spends_no_use():
    repository = MemoryRepository()
    storage = ObjectStorage(InMemoryObjectStore(), "the-service-secret")
    bus = bus_with(repository, storage)
    upload = uploaded(storage, b"title\nNIA\nISO 9001\n")

    rehearsed = bus(
        CommandImportCourses(upload=upload, format=ImportFormat.CSV, dry_run=True), Preview
    )
    done = bus(CommandImportCourses(upload=upload, format=ImportFormat.CSV), ResponseImport)

    assert rehearsed.data["created"] == 2
    assert done.created == 2
    assert sorted(one.title for one in repository.fetch_all(Course)) == ["ISO 9001", "NIA"]


def test_an_upload_without_a_storage_says_what_to_add():
    with pytest.raises(exceptions.ProgrammingError, match="dependency named 'storage'"):
        bus_with(MemoryRepository(), None)(
            CommandImportCourses(upload="any", format=ImportFormat.CSV)
        )


def test_the_import_by_upload_is_published_on_json_wires_and_the_one_with_bytes_is_not():
    bus = bus_with(MemoryRepository(), ObjectStorage(InMemoryObjectStore(), "secret"))

    published = [
        one.name for one in Catalog(bus).get_scalar_use_cases(filter_binaries_schema=True)
    ]

    assert "CommandImportCourses" in published
    assert "CommandLoadCourses" not in published
