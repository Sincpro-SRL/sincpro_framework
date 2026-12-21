"""The test environment on a real database: seeds set data up through the use cases, a test leaves
nothing behind — emptied or rolled back — the invariants find what a test left broken, and a
running server offers all of it over HTTP."""

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.auth import security
from sincpro_framework.context import InMemoryContexts, StoreSection
from sincpro_framework.testing import (
    FlowRecorder,
    Isolation,
    RemoteTestEnvironment,
    TestDatabase,
    TestEnvironment,
    TestStore,
    exceptions,
    testing_routes,
)
from tests.data_layer.orm.engines import POSTGRES_URL

from .members import (
    CommandRegisterMember,
    ResponseRegisterMember,
    bookkeeping_table,
    members_environment,
    members_named,
    members_table,
)

ENGINES = [None, *([POSTGRES_URL] if POSTGRES_URL else [])]
"""SQLite always; the Postgres of `SINCPRO_POSTGRES_URL` when one is given."""


def test_a_seed_sets_data_up_through_the_use_cases_and_answers_what_it_created(tmp_path):
    environment, database, _ = members_environment(tmp_path)
    environment.prepare()

    created = environment.seed("a_member_who_owes_negative_dues")

    assert set(created) == {"maria", "juan", "luis"}
    assert members_named(database) == ["María", "Juan", "Luis"]


def test_a_seed_runs_as_the_system():
    from sincpro_framework.testing import Seeds

    seeds = Seeds()

    @seeds.seed
    def who_runs_it() -> dict[str, str]:
        return {"subject": security.identity.subject}

    assert seeds.run("who_runs_it") == {"subject": "system"}


def test_a_seed_that_does_not_exist_names_the_ones_there_are(tmp_path):
    environment, _, _ = members_environment(tmp_path)

    try:
        environment.seed("three_members")
    except exceptions.ProgrammingError as error:
        assert "a_member_who_owes_negative_dues, two_members" in str(error)
    else:
        raise AssertionError("an unknown seed ran")


@pytest.mark.parametrize("url", ENGINES)
def test_a_test_leaves_every_table_empty_but_the_migrations_bookkeeping(tmp_path, url):
    environment, database, _ = members_environment(tmp_path, url=url)
    environment.prepare()
    with database.engine.begin() as connection:
        connection.execute(insert(bookkeeping_table).values(version_num="0192a1"))

    environment.begin_test()
    environment.seed("two_members")
    environment.end_test()

    assert members_named(database) == []
    with database.engine.connect() as connection:
        assert connection.execute(select(bookkeeping_table)).all() == [("0192a1",)]


@pytest.mark.parametrize("url", ENGINES)
def test_rolled_back_a_commit_of_the_code_is_seen_inside_the_test_and_gone_after(
    tmp_path, url
):
    environment, database, members = members_environment(tmp_path, Isolation.ROLLBACK, url)
    environment.prepare()

    environment.begin_test()
    members(CommandRegisterMember(name="María"), ResponseRegisterMember)
    with database.session() as session:
        inside = list(session.execute(select(members_table.c.name)).scalars())
    environment.end_test()

    assert inside == ["María"]
    assert members_named(database) == []


def test_an_invariant_a_test_broke_is_named_with_what_breaks_it(tmp_path):
    environment, _, _ = members_environment(tmp_path)
    environment.prepare()

    environment.begin_test()
    environment.seed("a_member_who_owes_negative_dues")
    broken = environment.end_test()

    assert broken == {"nobody_owes_negative_dues": ["Luis"]}


def test_an_invariant_a_test_breaks_on_purpose_is_left_out(tmp_path):
    environment, _, _ = members_environment(tmp_path)
    environment.prepare()

    environment.begin_test()
    environment.seed("a_member_who_owes_negative_dues")

    assert environment.end_test(leaving_out=["nobody_owes_negative_dues"]) == {}


class DatabaseDown(TestDatabase):
    """A database that fails where it is told to, beside others that do not."""

    def __init__(self, failing: str = "") -> None:
        self.failing = failing
        self.asked: list[str] = []

    def _asked(self, what: str) -> None:
        self.asked.append(what)
        if what == self.failing:
            raise ConnectionError("the database is down")

    def begin_test(self) -> None:
        self._asked("begin")

    def end_test(self) -> None:
        self._asked("end")


def test_a_database_that_cannot_be_cleaned_leaves_no_other_and_no_store_dirty():
    down, up, contexts = DatabaseDown("end"), DatabaseDown(), InMemoryContexts()
    environment = TestEnvironment(databases=[down, up], buses=[], stores=[contexts])
    environment.begin_test()
    contexts.save("tenant:acme", {"lang": "es"})

    with pytest.raises(ConnectionError, match="the database is down"):
        environment.end_test()

    assert up.asked == ["begin", "end"]
    assert TestStore(contexts).contents() == {}


def test_a_test_that_cannot_start_leaves_the_databases_it_began_as_they_were():
    up, down = DatabaseDown(), DatabaseDown("begin")

    with pytest.raises(ConnectionError, match="the database is down"):
        TestEnvironment(databases=[up, down], buses=[]).begin_test()

    assert up.asked == ["begin", "end"]


@pytest.mark.parametrize("url", ENGINES)
def test_a_statement_the_database_refused_is_on_its_step_with_the_error(tmp_path, url):
    _, database, _ = members_environment(tmp_path, url=url)
    failing = UseFramework("failing", log_after_execution=False)

    class CommandReadNothing(DataTransferObject):
        pass

    @failing.feature(CommandReadNothing)
    class ReadNothing(Feature):
        def execute(self, dto: CommandReadNothing) -> None:
            with database.engine.connect() as connection:
                with pytest.raises(DBAPIError):
                    connection.execute(text("SELECT * FROM no_such_table"))
                connection.rollback()
                connection.execute(text("SELECT 1"))

    recorder = FlowRecorder()
    recorder.watch(database.engine)
    with recorder.recording():
        failing(CommandReadNothing())

    refused, ran = recorder.flow().of(CommandReadNothing)[0].statements
    assert (refused.sql, refused.rows) == ("SELECT * FROM no_such_table", -1)
    assert "no_such_table" in refused.failure
    assert (ran.sql, ran.failure) == ("SELECT 1", "")


@pytest.mark.parametrize("url", ENGINES)
def test_a_step_carries_the_sql_it_ran_and_what_it_logged(tmp_path, url):
    environment, _, members = members_environment(tmp_path, url=url)
    environment.prepare()

    environment.begin_test()
    members(CommandRegisterMember(name="Ana"), ResponseRegisterMember)
    (registering,) = environment.flow().of(CommandRegisterMember)
    environment.end_test()

    (inserting,) = registering.statements
    assert inserting.sql.startswith("INSERT INTO members")
    assert "Ana" not in inserting.sql, "the values travel apart from the statement"
    (logged,) = [line for line in registering.logs if line.event == "registering a member"]
    assert (logged.level, logged.fields["name"]) == ("info", "Ana")


def test_a_test_leaves_no_state_in_any_store_of_its_buses(tmp_path):
    environment, _, members = members_environment(tmp_path)
    environment.prepare()
    drafts = members.store(StoreSection.DRAFTS)

    environment.begin_test()
    drafts.save("tenant:acme", {"lang": "es"})
    drafts.key_value_store().set("members:rate:USD", b'{"rate": "6.96"}')
    held = TestStore(drafts).contents()
    environment.end_test()

    assert held == {"tenant:acme": {"lang": "es"}, "members:rate:USD": {"rate": "6.96"}}
    assert TestStore(drafts).contents() == {}


def test_a_running_server_is_reset_seeded_and_read_back_over_http(tmp_path):
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway

    environment, database, members = members_environment(tmp_path)
    environment.prepare()
    app = FastApiGateway([members]).app()
    app.include_router(testing_routes(environment))
    try:
        server = RemoteTestEnvironment("http://testserver", http=TestClient(app))

        created = server.seed("two_members")
        TestClient(app).post(
            "/members/members",
            json={"name": "Ana"},
            headers={"x-correlation-id": "registering-ana"},
        )

        assert set(created) == {"maria", "juan"}
        assert server.flow("registering-ana").use_cases == ["members.CommandRegisterMember"]
        assert server.flow("registering-ana").steps[0].command == {
            "name": "Ana",
            "dues_owed": 0,
        }
        assert server.broken_invariants() == {}
        members.store(StoreSection.DRAFTS).save("tenant:acme", {"lang": "es"})
        assert server.store("members", StoreSection.DRAFTS) == {"tenant:acme": {"lang": "es"}}
        server.reset()
        assert server.store("members", StoreSection.DRAFTS) == {}
        assert members_named(database) == []
        assert server.flow("registering-ana").steps == []
    finally:
        environment.recorder.stop()


def test_a_service_watches_only_a_dependency_it_has_and_says_which_it_has(tmp_path):
    from sincpro_framework.testing import TestExposure

    environment, _, members = members_environment(tmp_path)
    exposure = TestExposure(members)
    exposure.watch("mailer")

    with pytest.raises(exceptions.ProgrammingError, match="has no dependency 'mailer'"):
        exposure.instrument(environment.recorder)
