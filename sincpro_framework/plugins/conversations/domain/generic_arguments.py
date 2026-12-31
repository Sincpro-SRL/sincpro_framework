"""The classes a project hands a DTO of conversations between its brackets."""

from typing import Any

from sincpro_framework.plugins.conversations.domain import exceptions


def generic_arguments(declared: type, *origins: type) -> tuple[Any, ...]:
    """The classes `declared` gave the first of `origins` it extends, refused when it extends none.

    class ResponseSalesTimeline(ResponseTimeline[SalesMessage, SalesEvent]): ...
    generic_arguments(ResponseSalesTimeline, ResponseTimeline)  ->  (SalesMessage, SalesEvent)

    class QueryMyInbox(Inbox[ResponseMyInbox]): ...
    generic_arguments(QueryMyInbox, Inbox, MarkNotificationsRead)   ->  (ResponseMyInbox,)
    """
    for klass in declared.__mro__:
        generic = getattr(klass, "__pydantic_generic_metadata__", None) or {}
        if generic.get("origin") in origins and generic.get("args"):
            return tuple(generic["args"])
    named = " nor ".join(one.__name__ for one in origins)
    raise exceptions.ProgrammingError(
        f"{declared.__name__} does not extend {named}: "
        f"class {declared.__name__}({origins[0].__name__}[…])"
    )
