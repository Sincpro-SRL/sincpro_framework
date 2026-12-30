"""The version of a program: one number for its backend, its screens and its window.

    ProgramVersion.read("4.0.0rc1").text       ->  "4.0.0-rc.1"      what installers read
    ProgramVersion.read("3.5.0") < ProgramVersion.read("4.0.0rc1") < ProgramVersion.read("4.0.0")

Context: a Python project writes its version as PEP 440 and Tauri reads SemVer. Both order
versions the same way once a development one is written so that SemVer puts it first.
"""

import re
from dataclasses import dataclass
from typing import Self

from sincpro_framework.entrypoints.desktop.core.domain import exceptions

FORM = re.compile(
    r"^(?P<release>\d+(?:\.\d+){0,2})(?:(?P<stage>a|b|rc|\.dev)(?P<number>\d+))?$"
)
STAGES: dict[str | None, str] = {
    ".dev": "0.dev",
    "a": "alpha",
    "b": "beta",
    "rc": "rc",
    None: "",
}
"""Each stage of PEP 440 as SemVer writes it, from the first to the last. A part made of digits is
the lowest for SemVer: `0.dev` is before `alpha`."""


@dataclass(frozen=True, order=True)
class ProgramVersion:
    """A version, compared as a person expects."""

    release: tuple[int, ...]
    stage: int
    """Its place among `STAGES`: a released version is after its candidates."""
    number: int

    @classmethod
    def read(cls, text: str) -> Self:
        """The version `text` writes, as `pyproject.toml` or as an installer has it.

        ProgramVersion.read("4.0")          ->  4.0.0
        ProgramVersion.read("4.0.0-rc.1")   ->  4.0.0rc1
        ProgramVersion.read("4.0.0+local")  ->  InvalidVersion
        """
        written = text.strip()
        for stage, installer in STAGES.items():
            if stage:
                written = written.replace(f"-{installer}.", stage)
        found = FORM.match(written)
        if found is None:
            raise exceptions.InvalidVersion(
                f"{text!r} is not a version an installer reads: write it as 4.0.0, or 4.0.0rc1 "
                "before it is released"
            )
        numbers = [int(part) for part in found["release"].split(".")]
        return cls(
            release=(*numbers, *[0] * (3 - len(numbers))),
            stage=list(STAGES).index(found["stage"]),
            number=int(found["number"] or 0),
        )

    @property
    def text(self) -> str:
        """The version as SemVer writes it: `4.0.0`, `4.0.0-rc.1`."""
        release = ".".join(str(part) for part in self.release)
        stage = list(STAGES.values())[self.stage]
        return f"{release}-{stage}.{self.number}" if stage else release
