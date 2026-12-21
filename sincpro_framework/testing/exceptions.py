"""The errors of the test environment: a seed or an environment written in a way that cannot
work, and a piece of a service its tests were not given."""

from sincpro_framework.exceptions import ProgrammingError


class NotExposed(ProgrammingError):
    """A record, a store or a probe the service's `TestExposure`s do not name — the testing
    routes answer it 404; any other error of theirs is the service's own."""
