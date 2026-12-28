"""A query is read strictly: a key the language does not have is refused, never ignored.

    Criteria.model_validate({"limit": 10})                      →  refused: 'limit' is not a key here
    Criteria.model_validate({"limit": 10}, context=TOLERANT)    →  read, 'limit' left out

Context: a typo in a query does not fail, it answers wrong — a dropped filter brings back more
rows than were asked for. RFC 9413 calls the cure virtuous intolerance; GraphQL, JSON:API query
parameters and Elasticsearch's query DSL all refuse what they do not know. `TOLERANT` is for the
client of another version, asked for where it is read.
"""

from typing import Any

from pydantic import BaseModel, ValidationInfo, model_validator

from sincpro_framework.ddd import exceptions
from sincpro_framework.sincpro_abstractions import (
    DataTransferObject,
    ImmutableDataTransferObject,
)

TOLERANT: dict[str, Any] = {"unknown_keys": "ignore"}
"""The validation context that reads a query leaving out the keys it does not know."""


def tolerates(info: ValidationInfo | None) -> bool:
    """Whether this validation was asked to leave unknown keys out (`context=TOLERANT`)."""
    return bool(
        info is not None and info.context and info.context.get("unknown_keys") == "ignore"
    )


def _without_unknown_keys(model: type[BaseModel], data: Any, info: ValidationInfo) -> Any:
    """Under `TOLERANT`, `data` without the keys `model` does not have — by name or alias — so
    `extra="forbid"` never sees them; otherwise the data passes untouched and is refused.

        {"field": "a", "value": 1, "boost": 2}, TOLERANT   ->  {"field": "a", "value": 1}
    """
    if not (isinstance(data, dict) and tolerates(info)):
        return data
    known = set(model.model_fields) | {
        field.alias for field in model.model_fields.values() if field.alias
    }
    return {key: value for key, value in data.items() if key in known}


class Strict(DataTransferObject, extra="forbid"):
    """A part of the query language: an unknown key is refused, unless the reading tolerates it."""

    @model_validator(mode="before")
    @classmethod
    def _tolerated(cls, data: Any, info: ValidationInfo) -> Any:
        """The data this model reads (`_without_unknown_keys`)."""
        return _without_unknown_keys(cls, data, info)

    @classmethod
    def known_keys_of(cls, value: dict[str, Any], tolerant: bool) -> dict[str, Any]:
        """A node's mapping with only the keys this model takes — the same rule as the
        validator, for the nodes read by hand before a model is built.

            Condition.known_keys_of({"field": "a", "valeu": 1}, False)
            ->  InvalidCriteria: a filter node has no 'valeu'; it takes [...]
            Condition.known_keys_of({"field": "a", "valeu": 1}, True)   ->  {"field": "a"}
        """
        known = set(cls.model_fields)
        unknown = sorted(set(value) - known)
        if unknown and not tolerant:
            raise exceptions.InvalidCriteria(
                f"a filter node has no {', '.join(repr(one) for one in unknown)}; "
                f"it takes {sorted(known)}"
            )
        return {key: one for key, one in value.items() if key in known}


class StrictValue(
    ImmutableDataTransferObject,
    extra="forbid",
    populate_by_name=True,
    serialize_by_alias=True,
):
    """A value inside a query — `{"$": "today"}`, a period, a span —: read as strictly as the
    rest of the language, and immutable, since conditions share it. Its keyword is written `$`
    and read by either name."""

    @model_validator(mode="before")
    @classmethod
    def _tolerated(cls, data: Any, info: ValidationInfo) -> Any:
        """The data this value reads (`_without_unknown_keys`)."""
        return _without_unknown_keys(cls, data, info)
