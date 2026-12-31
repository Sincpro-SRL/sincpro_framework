"""Field access — the fields of an aggregate the execution in play may not read, and may not write:
the column half of access control, as a data filter is the row half. A policy is applied for an
execution (`FieldAccess.applied`) — auth applies one per call, for the identity in play
(`AccessControl.field_rule`) —, and what a caller sends and is answered asks it:

    an answer, an export, a preview, a draft, a reference, a history   the unreadable left out
    a filter a caller sent on an unreadable field         dropped, reported `not_readable`
    an order, a grouping or a measure a caller sent on one          refused
    a form or an import that sends an unreadable field    refused, whatever its value
    one that changes an unwritable field                  refused (`apply_values`)

    class NoMargins(FieldAccess):
        def unreadable(self, aggregate):
            return frozenset({"margin"}) if aggregate is Invoice else frozenset()

    with FieldAccess.applied(NoMargins()):
        billing(QueryGetInvoice(id=…))       ->  the invoice, no margin

Context: it knows nothing of identities nor of permissions — whoever applies it does. It judges
the caller's input (`readable_criteria`, `apply_values`) and the answers, never what the code
reads or the framework adds — the key a record is found by, the execution's filters: those read
every field. A filter on an unreadable field is dropped rather than refused, as every condition
a model cannot use is: the answer is never narrowed by a value the caller may not read. Code
outside an execution that applied one reads and writes every field.
"""

from collections.abc import Generator
from contextlib import contextmanager

from sincpro_framework.context import ContextLevel, context_scopes, use_context
from sincpro_framework.ddd import exceptions


class FieldAccess:
    """Which fields of an aggregate the execution in play may not read, and may not write —
    none, by default."""

    def unreadable(self, aggregate: type) -> frozenset[str]:
        """The fields of `aggregate` the execution in play may not read."""
        return frozenset()

    def unwritable(self, aggregate: type) -> frozenset[str]:
        """The fields of `aggregate` the execution in play may not change."""
        return frozenset()

    def caller_key(self) -> str | None:
        """Who this policy is computed for, when it depends on the caller — auth's field rules —;
        `None` by default. An answer written under it and reused by another call (a cached
        Query's) is partitioned by it, so no caller is served a field it may not read."""
        return None

    def refusal(self, aggregate: type, field: str, writing: bool) -> Exception:
        """What reading — ordering, folding, plucking — or `writing` a field it may not raises:
        an `InvalidCriteria` or an `InvalidValue` by default; auth answers `PermissionDenied`.
        """
        if writing:
            return exceptions.InvalidValue(
                f"{aggregate.__name__}.{field} may not be changed here", field=field
            )
        return exceptions.InvalidCriteria(
            f"{aggregate.__name__}.{field} may not be read here"
        )

    @staticmethod
    def current() -> "FieldAccess":
        """The policy the execution in play applies — one that restricts nothing, outside any."""
        found = use_context().get(FieldAccess)
        return found if isinstance(found, FieldAccess) else UNRESTRICTED

    @staticmethod
    @contextmanager
    def applied(policy: "FieldAccess") -> Generator[None]:
        """`policy` for the block and everything it calls — a nested Feature, a thread handed
        the context; the nearest block decides. Nothing of it is stored."""
        with context_scopes.child(
            ContextLevel.SCOPE,
            {FieldAccess: policy},
            label="field access",
            saved=False,
            transparent=True,
        ):
            yield


UNRESTRICTED = FieldAccess()
"""The policy of an execution that applied none: every field read and written."""
