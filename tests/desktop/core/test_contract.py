"""The lines the two processes say, read from the one file the tests of Rust read too."""

import json
from pathlib import Path

import pytest

import sincpro_framework.entrypoints.desktop
from sincpro_framework.entrypoints.desktop.core.domain.contract import (
    CONTRACT,
    BackendStatus,
    Failed,
    FailureCode,
    Launch,
    Preparing,
    Ready,
)

RUNTIME = Path(sincpro_framework.entrypoints.desktop.__file__).parent / "runtime"
EXAMPLES = json.loads((RUNTIME / "tests/contract.json").read_text(encoding="utf-8"))
SAID_WITH = {
    BackendStatus.PREPARING: Preparing,
    BackendStatus.READY: Ready,
    BackendStatus.FAILED: Failed,
}


@pytest.mark.parametrize("example", EXAMPLES["states"], ids=json.dumps)
def test_every_line_is_written_as_the_runtime_reads_it(example):
    said = SAID_WITH[example["state"]].model_validate(example)

    assert json.loads(said.model_dump_json(exclude_none=True)) == example


def test_the_first_line_is_the_one_the_runtime_writes():
    assert Launch.model_validate(EXAMPLES["launch"]) == Launch(
        contract=CONTRACT,
        key="3f0c2a4e",
        program_folder=Path("/opt/example"),
        data_folder=Path("/home/ana/.local/share/com.example.pos"),
        use_copy=True,
        restore=Path("/media/usb/com.example.pos 4.0.0 TILL-1-7f3a 2026-12-30 081502.zip"),
    )


def test_there_is_an_example_of_every_failure_so_none_is_unknown_to_the_window():
    """A code only one side knows would leave a person before a page that says nothing."""
    codes = {one["code"] for one in EXAMPLES["states"] if one["state"] == "failed"}

    assert codes == set(FailureCode)


@pytest.mark.parametrize("code", FailureCode)
def test_a_person_reads_why_it_did_not_start_in_each_language(code):
    texts = (RUNTIME / "page/texts.js").read_text(encoding="utf-8")

    assert texts.count(f"    {code}: ") == len(("english", "spanish"))
