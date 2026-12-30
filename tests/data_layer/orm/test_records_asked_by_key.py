"""A record is asked by the key its entity is known by — a page by its number, a voucher by its
code —, and a text that is no key of that kind names no record: never the first of the table.

    Get(id="7")            ->  the page numbered 7
    Get(id="seventeen")    ->  AggregateNotFound: no number is written so
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Column, Integer, Text, Uuid
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.common.failures import problem_of
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    archive_columns,
    entity_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    ArchivableMixin,
    Archive,
    Delete,
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    Get,
    GetMany,
    PreviewEntity,
    ResponseEdit,
    ResponsePreviewEntity,
    ResponseRecord,
    ResponseRecords,
    Restore,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class Page(ArchivableMixin, Entity):
    number: int = 0
    text: str = ""

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "number"


CODE = UUID("0192f3a4-0000-7000-8000-000000000001")


@dataclass(kw_only=True)
class Voucher(Entity):
    code: UUID = CODE
    amount: int = 0

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "code"


records = registry()
map_aggregates(
    records,
    {
        Page: entity_table(
            "keyed_page",
            records.metadata,
            Column("number", Integer, unique=True),
            Column("text", Text),
            *archive_columns(),
        ),
        Voucher: entity_table(
            "keyed_voucher",
            records.metadata,
            Column("code", Uuid, unique=True),
            Column("amount", Integer),
        ),
    },
)


class ResponsePage(ResponseRecord):
    page: Page


class ResponsePages(ResponseRecords):
    pages: list[Page]


class ResponseEditPage(ResponseEdit):
    page: Page


class ResponseVoucher(ResponseRecord):
    voucher: Voucher


class QueryGetPage(Get[Page, ResponsePage]):
    pass


class QueryGetPages(GetMany[Page, ResponsePages]):
    pass


class QueryPreviewPage(PreviewEntity[Page, ResponsePreviewEntity]):
    pass


class CommandEditPage(Edit[Page, ResponseEditPage]):
    pass


class CommandDeletePage(Delete[Page]):
    pass


class CommandArchivePage(Archive[Page]):
    pass


class CommandRestorePage(Restore[Page]):
    pass


class QueryGetVoucher(Get[Voucher, ResponseVoucher]):
    pass


type Store = MemoryRepository | Repository


@pytest.fixture(params=[*ENGINES, pytest.param(None, id="memory")])
def store(request):
    if request.param is None:
        yield MemoryRepository()
        return
    database = fresh(request.param, records.metadata)
    yield Repository(database)
    database.engine.dispose()


@pytest.fixture
def desk(store: Store):
    """The forms of pages and vouchers, over the pages 7 and 8 and one voucher."""
    store.save([Page(number=7, text="seven"), Page(number=8, text="eight")])
    store.save(Voucher(code=CODE, amount=50))
    desk = UseFramework("keyed", log_after_execution=False)
    desk.add_dependency("repository", store)
    desk.store_context_in(InMemoryContexts())

    @desk.feature(
        [
            QueryGetPage,
            QueryGetPages,
            QueryPreviewPage,
            CommandEditPage,
            CommandDeletePage,
            CommandArchivePage,
            CommandRestorePage,
        ]
    )
    class PageForms(EntityEdits[Page]):
        pass

    @desk.feature(QueryGetVoucher)
    class VoucherForms(EntityEdits[Voucher]):
        pass

    with desk.context({"user_id": "ana"}):
        yield desk


def pages_of(store: Store) -> dict[int, str]:
    """The text stored of each page, by its number, the archived ones left out."""
    return {page.number: page.text for page in store.fetch_all(Page)}


def test_a_record_is_found_by_the_text_of_its_key(desk):
    assert desk(QueryGetPage(id="7"), ResponsePage).page.text == "seven"
    assert desk(QueryGetVoucher(id=str(CODE)), ResponseVoucher).voucher.amount == 50


@pytest.mark.parametrize(
    "asked",
    [
        QueryGetPage(id="seventeen"),
        QueryPreviewPage(id="seventeen", values={"text": "written"}),
        CommandDeletePage(id="seventeen"),
        CommandArchivePage(id="seventeen"),
        CommandRestorePage(id="seventeen"),
        CommandDeletePage(id="seventeen", dry_run=True),
        QueryGetVoucher(id="the first one"),
    ],
    ids=lambda asked: type(asked).__name__,
)
def test_a_text_no_key_is_written_as_names_no_record(store: Store, desk, asked: Any):
    with pytest.raises(ddd_exceptions.AggregateNotFound):
        desk(asked)
    assert pages_of(store) == {7: "seven", 8: "eight"}


def test_the_keys_that_name_no_record_are_missing_and_the_others_answered(desk):
    answered = desk(QueryGetPages(ids=["8", "seventeen", "7", "9"]), ResponsePages)
    assert [page.number for page in answered.pages] == [8, 7]
    assert answered.missing == ["seventeen", "9"]

    none = desk(QueryGetPages(ids=["seventeen"]), ResponsePages)
    assert (none.pages, none.missing) == ([], ["seventeen"])
    assert none.model_version == answered.model_version != ""


@pytest.mark.parametrize("action", [EditAction.SAVE, EditAction.SAVE_DRAFT])
def test_an_edit_under_a_text_no_key_is_written_as_is_refused(store: Store, desk, action):
    """An `Edit` creates the record its key names when there is none: no page takes this one."""
    with pytest.raises(
        ddd_exceptions.InvalidValue, match="cannot take 'seventeen'"
    ) as refused:
        desk(
            CommandEditPage(id="seventeen", values={"text": "written"}, action=action),
            ResponseEditPage,
        )
    assert problem_of(refused.value).errors[0].pointer == "#/id"
    assert pages_of(store) == {7: "seven", 8: "eight"}


def test_a_record_created_under_its_key_holds_it_as_its_field_does(store: Store, desk):
    desk(
        CommandEditPage(id="9", values={"text": "nine"}, action=EditAction.SAVE),
        ResponseEditPage,
    )
    assert pages_of(store) == {7: "seven", 8: "eight", 9: "nine"}


def test_an_archived_record_is_restored_by_its_key(store: Store, desk):
    desk(CommandArchivePage(id="7"))
    assert pages_of(store) == {8: "eight"}
    desk(CommandRestorePage(id="7"))
    assert pages_of(store) == {7: "seven", 8: "eight"}
