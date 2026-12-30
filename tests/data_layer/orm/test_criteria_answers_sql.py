"""The shared answers, given by the database.

`tests/ddd/criteria/criteria-answers.json` holds what a criteria answers over a model — pages and
their cursors, what is dropped, groups and their measures —, written by the memory store
(`test_criteria_answers.py`) and copied by the TypeScript client. This asks the same questions to
the engine production reads with, over the same records, and expects what the file says.
"""

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import Boolean, Column, Date, DateTime, Enum, Integer, Numeric, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm import map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from tests.ddd.criteria.test_criteria_answers import (
    ANSWERS,
    Invoice,
    State,
    answers_of,
    comparable,
    criteria_of,
    grouped,
    in_context,
    invoices,
    refusal_of,
    when,
)

from .engines import fresh

WRITTEN = json.loads(ANSWERS.read_text())
QUESTIONS, REFUSED = WRITTEN["questions"], WRITTEN["refused"]

billing = registry()
invoice_table = entity_table(
    "invoice",
    billing.metadata,
    Column("number", Text, nullable=False),
    Column("customer", Text),
    Column("state", Enum(State, native_enum=False)),
    Column("items", Integer),
    Column("total", Numeric(12, 2)),
    Column("settled", Boolean),
    Column("due", Date),
    Column("issued_at", DateTime(timezone=True)),
    Column("received", Text),
)
map_aggregates(billing, {Invoice: invoice_table})


@pytest.fixture
def store(engine_url: str) -> Repository:
    repository = Repository(fresh(engine_url, billing.metadata))
    repository.save(invoices())
    return repository


def without_zones(answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The answers as SQLite gives them: it keeps no zone, so an instant comes back as UTC reads
    it and says none, in a measure and inside a cursor, which is told by what it carries."""

    def carried(cursor: re.Match[str]) -> str:
        """The keys of a cursor and their order, in place of its token."""
        token = cursor[1] + "=" * (-len(cursor[1]) % 4)
        return f'"cursor": {json.dumps(json.loads(base64.urlsafe_b64decode(token)))}'

    written = re.sub(r'"cursor": "([^"]+)"', carried, json.dumps(answers, default=str))
    return json.loads(re.sub(r"(T\d\d:\d\d:\d\d)(?:Z|\+00:00)", r"\1", written))


@pytest.mark.parametrize("asked", QUESTIONS, ids=lambda asked: asked["name"])
def test_the_database_answers_each_question_as_the_file_says(store, asked):
    criteria = criteria_of(asked)
    folded = {measure.function for measure in criteria.grouping.measures.values()}
    if folded & {"median", "percentile"} and not store.capabilities.percentiles:
        with pytest.raises(exceptions.InvalidCriteria, match="does not compute percentiles"):
            answers_of(store, asked)
        return

    answers, expected = answers_of(store, asked), asked["answers"]
    for answer in (*answers, *expected):
        if "groups" in answer:
            answer["groups"] = comparable(answer["groups"])
    if store.database.engine.dialect.name == "sqlite":
        answers, expected = without_zones(answers), without_zones(expected)

    assert answers == expected
    with in_context(asked):
        for group in (
            store.group_by_levels(Invoice, criteria) if criteria.grouping.asked else ()
        ):
            if group.openable:
                assert store.count(Invoice, group.criteria).value == group.count


@pytest.mark.parametrize("asked", REFUSED, ids=lambda asked: asked["name"])
def test_the_database_refuses_with_the_same_words(store, asked):
    assert refusal_of(store, asked) == asked["message"]


def test_an_instant_saved_in_another_zone_is_the_same_instant(store):
    in_la_paz = datetime(2026, 1, 9, 20, tzinfo=timezone(timedelta(hours=-4)))
    store.save(Invoice(id="i008", number="008", issued_at=in_la_paz))
    midnight = {"selection": when("issued_at", "=", "2026-01-10T00:00:00Z")}

    assert store.search(Invoice, criteria_of(midnight)).ids == ["i001", "i008"]


def test_a_text_that_only_starts_with_a_date_is_refused_beside_one_that_is(store):
    store.save(Invoice(id="i008", number="008", received="2026-01-31 or so"))

    with pytest.raises(exceptions.InvalidCriteria, match="'2026-01-31 or so' is not a date"):
        store.group_by_levels(
            Invoice, criteria_of(grouped({"field": "received", "grain": "month"}))
        )
