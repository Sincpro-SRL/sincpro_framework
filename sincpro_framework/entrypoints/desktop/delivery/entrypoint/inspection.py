"""Inspect a project in a process of its own, and write what was found:

python -m sincpro_framework.entrypoints.desktop.delivery.entrypoint.inspection <project> <data> <answer>
"""

import sys
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.services.inspection import inspect_project


def main(argv: list[str]) -> int:
    """Inspect the project of the first folder on the second, which is empty; the answer is written
    in the third path."""
    project, data_folder, answer = (Path(given) for given in argv)
    found = inspect_project(read_project(project), data_folder)
    answer.write_text(found.model_dump_json(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
