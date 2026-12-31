"""The errors of a DTO that did not validate, as a wire writes them."""

import json
from typing import Any

from pydantic import ValidationError


def json_safe_validation_errors(error: ValidationError) -> list[dict[str, Any]]:
    """What pydantic says of each field, all of it JSON.

    Context: for a value a validator refused, pydantic hands over the exception itself, which JSON
    cannot write: the answer to a wrong request would break the server instead of saying what is
    wrong with it. What JSON does not know is written as its text.
    """
    return json.loads(json.dumps(error.errors(), default=str))
