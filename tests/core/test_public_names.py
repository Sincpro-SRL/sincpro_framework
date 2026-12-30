"""A name a project imports does not disappear from one version to the next in silence, and says what
it is.

`docs/public-names.md` holds every one: what each package lists in `__all__`, what it loads lazily,
and what the README, the docs and the skills teach to import from a module. The page is committed, so
a public name taken away is a line somebody took out by hand, in sight of whoever reads the pull
request — and not a service that stops starting when it takes the next version. `make public-names`
writes the new ones and leaves the ones that are gone.
"""

from tests.core.public_names import public_names, what_it_is, written_names


def test_no_public_name_is_gone() -> None:
    gone = sorted(written_names() - public_names())
    assert not gone, (
        f"a project that imports {', '.join(gone)} would stop starting with this version. Keep "
        "the name answering, or take its line out of docs/public-names.md and say it in the title "
        "of the pull request: `major(…)`"
    )


def test_every_public_name_is_written_down() -> None:
    new = sorted(public_names() - written_names())
    assert not new, f"run `make public-names` to write {', '.join(new)}"


def test_every_public_name_says_what_it_is() -> None:
    silent = [one for one in sorted(public_names()) if not what_it_is(*one.rsplit(".", 1))]
    assert not silent, f"write a docstring that begins with what it is: {', '.join(silent)}"
