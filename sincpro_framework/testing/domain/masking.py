"""What changes on every run, replaced in JSON values — so two runs of the same behaviour write the
same snapshot.

    masked({"id": "0192a1c4-…", "name": "Ana"})   ->  {"id": "<id>", "name": "Ana"}
"""

import re
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

_TOKEN = re.compile(
    r"\beyJ[\w-]+\.[\w-]+\.[\w-]*|(?<![A-Za-z0-9])(?:(?:rt|sid|ot|cs|cl)_)+[\w~-]{20,}"
)
"""A signed token (JWT), and the random ones the framework's auth issues, by their prefixes."""
_IDENTIFIER = re.compile(
    r"(?<![0-9A-Za-z])(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[0-9a-f]{32})(?![0-9A-Za-z])"
)
_MOMENT = re.compile(
    r"(?<!\d)\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:?\d{2}|Z)?(?!\d)"
)
_NEAR = timedelta(days=1)
"""How close to its step a number read as seconds or milliseconds of the clock is a moment."""


def _of_the_clock(value: int | float, near: datetime) -> bool:
    """Whether `value` is the clock's around `near`, in seconds or in milliseconds — a draft's or
    an interaction's version, a token's expiry."""
    second, around = near.timestamp(), _NEAR.total_seconds()
    return abs(value - second) < around or abs(value / 1000 - second) < around


def masked(
    value: Any, near: datetime | None = None, leaving_out: Collection[str] = ()
) -> Any:
    """`value` with what changes on every run replaced, wherever it is in a text and inside lists
    and objects too: an identifier by `<id>`, a moment by `<moment>`, a token by `<token>`. With
    `near`, a number that is the clock's around it is a moment too. The keys named in
    `leaving_out` are not in it.

        masked({"id": "0192a1c4-…", "at": "2026-12-21T10:00:00", "name": "Ana"})
            ->  {"id": "<id>", "at": "<moment>", "name": "Ana"}
        masked("interaction:Review:01a29a9b604872d694f5fc6dd17adcf4")
            ->  "interaction:Review:<id>"
    """
    if isinstance(value, dict):
        fields: dict[str, Any] = {}
        for key, one in value.items():
            if key in leaving_out:
                continue
            name, repeated = masked(key), 1
            while name in fields:
                repeated += 1
                name = f"{masked(key)} {repeated}"
            fields[name] = masked(one, near, leaving_out)
        return fields
    if isinstance(value, list | tuple):
        return [masked(one, near, leaving_out) for one in value]
    if isinstance(value, str):
        for changing, written in (
            (_TOKEN, "<token>"),
            (_IDENTIFIER, "<id>"),
            (_MOMENT, "<moment>"),
        ):
            value = changing.sub(written, value)
        return value
    if near is not None and isinstance(value, int | float) and not isinstance(value, bool):
        return "<moment>" if _of_the_clock(value, near) else value
    return value
