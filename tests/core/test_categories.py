"""What runs on every push and what does not is what the table says."""

from tests.categories import HERE, ON_REQUEST, category_of


def test_every_name_of_the_table_is_there() -> None:
    """One that is moved or renamed would run on every push again, and nobody would know."""
    names = [name for names in ON_REQUEST.values() for name in names]

    assert [name for name in names if not (HERE / name).exists()] == []


def test_the_longest_name_that_fits_a_test_is_its_category() -> None:
    assert category_of(HERE / "realworld/test_reporting.py") == "integration"
    assert category_of(HERE / "realworld/test_stress.py") == "load"
    assert category_of(HERE / "entrypoints/desktop/packed/test_updates.py") == "desktop"
    assert category_of(HERE / "core/test_categories.py") is None
