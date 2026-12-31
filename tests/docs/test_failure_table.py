"""The table of `docs/core/failures.md` says what each wire answers for each kind of failure: read
beside the code, so a kind that is added or changed is told there too."""

import re
from pathlib import Path

import pytest

pytest.importorskip("grpc")

from sincpro_framework.common.failures import HTTP_STATUS_OF, NEXT_STEP_OF, PERMANENT
from sincpro_framework.entrypoints.adapters.grpc.wire import CODE_OF
from sincpro_framework.entrypoints.adapters.rpc.errors import BY_KIND
from sincpro_framework.exceptions import FailureKind

PAGE = Path(__file__).resolve().parents[2] / "docs" / "core" / "failures.md"
ROW = re.compile(
    r"^\| `([A-Z_]+)` \| (\d+) \| (-\d+) \| `([A-Z_]+)` \| `([a-z_]+)` \| (dead letter|again) \|$",
    re.MULTILINE,
)


def test_the_page_of_failures_says_what_every_wire_answers_for_each_kind() -> None:
    written = {
        name: (int(status), int(code), grpc_code, next_step, queue)
        for name, status, code, grpc_code, next_step, queue in ROW.findall(
            PAGE.read_text(encoding="utf-8")
        )
    }

    assert written == {
        kind.name: (
            HTTP_STATUS_OF[kind],
            BY_KIND[kind.value].code,
            CODE_OF[kind].name,
            NEXT_STEP_OF[kind].value,
            "dead letter" if kind in PERMANENT else "again",
        )
        for kind in FailureKind
    }
