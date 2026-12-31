"""An object by the text that names it: what a command, a manifest and another process say."""

import json

import pytest

from sincpro_framework.common.naming import NamesNoObject, imported_object


def test_the_object_a_text_names_is_answered_with_its_module_imported():
    assert imported_object("json:loads") is json.loads


@pytest.mark.parametrize("name", ["json", "json:", ":loads", ""])
def test_a_text_that_names_no_object_says_how_to_write_it(name):
    with pytest.raises(NamesNoObject, match="names no object: write it as module:name"):
        imported_object(name)


def test_what_is_not_there_is_the_error_of_python():
    """Told apart from a wrong text: the module and the attribute are the ones to look at."""
    with pytest.raises(ModuleNotFoundError, match="no_such_module"):
        imported_object("no_such_module:billing")
    with pytest.raises(AttributeError, match="biling"):
        imported_object("json:biling")
