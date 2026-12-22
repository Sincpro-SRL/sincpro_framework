"""The pytest plugin as a project uses it: its `test_environment` fixture in conftest, a seed
marker, `testing.flow`, and a test that breaks an invariant failing with the invariant's name.
"""

import pytest

CONFTEST = """
from pathlib import Path
import tempfile

import pytest

from tests.testing.members import members_environment

pytest_plugins = ("sincpro_framework.testing.plugin",)

environment, database, members = members_environment(Path(tempfile.mkdtemp()))


@pytest.fixture(scope="session")
def test_environment():
    return environment
"""

TESTS = """
import pytest
from sqlalchemy.exc import OperationalError

from sincpro_framework.exceptions import ProgrammingError

from tests.testing.members import (
    CommandRegisterMember,
    ResponseRegisterMember,
    members_named,
)
from conftest import database, members


@pytest.mark.seed("two_members")
def test_a_marked_seed_ran_before_the_test(testing):
    assert set(testing.created) == {"maria", "juan"}
    members(CommandRegisterMember(name="Ana"), ResponseRegisterMember)
    assert testing.flow.use_cases[-1] == "members.CommandRegisterMember"
    assert members_named(database) == ["María", "Juan", "Ana"]


def test_every_test_starts_from_an_empty_database(testing):
    assert members_named(database) == []
    assert testing.flow.steps == []


@pytest.mark.seed("a_member")
def test_what_a_seed_answers_as_a_dto_is_created_field_by_field(testing):
    ana = testing.created["id"]
    juan = testing.seed("a_member", name="Juan")
    assert testing.created["id"] == juan.id != ana


@pytest.mark.seed("a_member")
def test_what_one_action_did_is_read_apart(testing):
    with pytest.raises(OperationalError), testing.recording() as registering:
        with testing.nothing_changes(), testing.refusing_writes("members"):
            members(CommandRegisterMember(name="Eva"))
    assert registering.outline == ["members.CommandRegisterMember"]
    assert registering.only(CommandRegisterMember).outcome == "failed"
    assert len(testing.flow.steps) == 2

    assert [row["name"] for row in testing.rows("members")] == ["Ana"]
    with pytest.raises(AssertionError, match="something changed:(?s:.*)members: .*Eva"):
        with testing.nothing_changes():
            members(CommandRegisterMember(name="Eva"))
    with pytest.raises(AssertionError, match="something changed"):
        with testing.nothing_changes():
            members(CommandRegisterMember(name="Iris"))
            raise TimeoutError("after it wrote")
    with pytest.raises(TimeoutError), testing.nothing_changes():
        raise TimeoutError("before it wrote")
    with pytest.raises(ProgrammingError, match="no database .* 'member': they have members"):
        testing.rows("member")


@pytest.mark.seed("a_member_who_owes_negative_dues")
def test_one_that_breaks_an_invariant(testing):
    pass


@pytest.mark.seed("a_member_who_owes_negative_dues")
@pytest.mark.without_invariants("nobody_owes_negative_dues")
def test_one_that_breaks_it_on_purpose(testing):
    pass
"""


def test_the_plugin_seeds_records_isolates_and_checks_the_invariants(
    pytester: pytest.Pytester,
):
    pytester.makeconftest(CONFTEST)
    pytester.makepyfile(test_members=TESTS)

    result = pytester.runpytest_subprocess("-p", "no:cacheprovider", "-q")

    # the body of the one that breaks it passed; the check after it is its error
    result.assert_outcomes(passed=6, errors=1)
    result.stdout.fnmatch_lines(
        ["*invariants broken by this test: {'nobody_owes_negative_dues':*Luis*"]
    )
