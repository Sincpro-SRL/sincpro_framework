"""Demo data loaded through imports: fixed records a project names by a text identity
(`Organo(id="DIRECTORIO")`), the records that name them, and records whose lists are empty.

An entity's `id` is a text: a UUID v7 when the framework gives it, the project's own text when it
gives one. An import reads it as that field reads it, so a fixed record is found by its `id` as
any other. A blank value of a list or a mapping that is never `None` writes the empty one.
"""

import json
from dataclasses import dataclass, field

import pytest

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Entity,
    EntityImports,
    EntityKey,
    Import,
    ImportFormat,
    ResponseImport,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions


@dataclass
class Organo(Entity):
    nombre: str = ""


@dataclass
class Miembro(Entity):
    organo_id: "EntityKey[Organo]" = ""
    nombre: str = ""


@dataclass
class Curso(Entity):
    titulo: str = ""
    expositores: list[str] = field(default_factory=list)
    horarios: dict[str, str] = field(default_factory=dict)
    temas: list[str] | None = None


class CommandImportOrganos(Import[Organo, ResponseImport]):
    pass


class CommandImportMiembros(Import[Miembro, ResponseImport]):
    pass


class CommandImportCursos(Import[Curso, ResponseImport]):
    pass


def bus_with(repository: MemoryRepository) -> UseFramework:
    bus = UseFramework("fixed-records", log_after_execution=False)
    bus.add_dependency("repository", repository)

    @bus.feature([CommandImportOrganos, CommandImportMiembros, CommandImportCursos])
    class Imports(EntityImports[Organo]):
        pass

    return bus


def json_of(records: list[dict]) -> bytes:
    return json.dumps(records).encode()


def test_a_record_named_by_a_text_identity_is_created_under_it_and_found_by_it_again():
    repository = MemoryRepository()
    bus = bus_with(repository)

    created = bus(
        CommandImportOrganos(
            content=b"id,nombre\nDIRECTORIO,Directorio\nTRIBUNAL_HONOR,Tribunal\n",
            format=ImportFormat.CSV,
        ),
        ResponseImport,
    )
    updated = bus(
        CommandImportOrganos(
            content=json_of([{"id": "DIRECTORIO", "nombre": "Directorio general"}]),
            format=ImportFormat.JSON,
        ),
        ResponseImport,
    )

    assert (created.created, updated.updated) == (2, 1)
    stored = {one.id: one.nombre for one in repository.fetch_all(Organo)}
    assert stored == {"DIRECTORIO": "Directorio general", "TRIBUNAL_HONOR": "Tribunal"}


def test_a_key_to_a_record_with_a_text_identity_finds_it_by_its_id():
    repository = MemoryRepository()
    repository.add(Organo(id="DIRECTORIO", nombre="Directorio"))
    repository.add(Organo(id="TRIBUNAL_HONOR", nombre="Tribunal"))

    done = bus_with(repository)(
        CommandImportMiembros(
            content=json_of(
                [
                    {"organo_id": "DIRECTORIO", "nombre": "Ana"},
                    {"organo_id": {"id": "TRIBUNAL_HONOR"}, "nombre": "Luis"},
                ]
            ),
            format=ImportFormat.JSON,
        ),
        ResponseImport,
    )

    assert (done.created, done.skipped) == (2, [])
    stored = {one.nombre: one.organo_id for one in repository.fetch_all(Miembro)}
    assert stored == {"Ana": "DIRECTORIO", "Luis": "TRIBUNAL_HONOR"}


def test_a_key_to_a_text_identity_no_record_holds_is_refused_naming_it():
    with pytest.raises(ddd_exceptions.ImportRefused, match="no Organo has id 'ASAMBLEA'"):
        bus_with(MemoryRepository())(
            CommandImportMiembros(
                content=json_of([{"organo_id": "ASAMBLEA", "nombre": "Ana"}]),
                format=ImportFormat.JSON,
            )
        )


def test_an_empty_list_or_mapping_writes_the_empty_one_and_an_optional_one_none():
    repository = MemoryRepository()

    done = bus_with(repository)(
        CommandImportCursos(
            content=json_of(
                [{"titulo": "NIA", "expositores": [], "horarios": {}, "temas": []}]
            ),
            format=ImportFormat.JSON,
        ),
        ResponseImport,
    )

    assert (done.created, done.skipped) == (1, [])
    [curso] = repository.fetch_all(Curso)
    assert (curso.expositores, curso.horarios, curso.temas) == ([], {}, None)


def test_a_blank_cell_of_a_list_or_a_mapping_clears_it_to_the_empty_one():
    repository = MemoryRepository()
    bus = bus_with(repository)
    bus(
        CommandImportCursos(
            content=json_of(
                [
                    {
                        "id": "NIA",
                        "titulo": "NIA",
                        "expositores": ["Ana"],
                        "horarios": {"lunes": "19:00"},
                        "temas": ["auditoría"],
                    }
                ]
            ),
            format=ImportFormat.JSON,
        )
    )

    done = bus(
        CommandImportCursos(
            content=b"id,titulo,expositores,horarios,temas\nNIA,NIA,,,\n",
            format=ImportFormat.CSV,
        ),
        ResponseImport,
    )

    assert (done.updated, done.skipped) == (1, [])
    [curso] = repository.fetch_all(Curso)
    assert (curso.expositores, curso.horarios, curso.temas) == ([], {}, None)
