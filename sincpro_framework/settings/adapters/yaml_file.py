"""The project's file: the document as written."""

from typing import Any

import yaml


def load_yaml_file(file_path: str) -> dict[str, Any]:
    """The YAML file at `file_path`, parsed with `safe_load` — no tag of the file builds a
    Python object. It is read as UTF-8 on every system: Windows' own default is another one.

        load_yaml_file("conf/payments.yml")   ->  {"sincpro_payments_sdk": {"qr": {...}}}
    """
    with open(file_path, encoding="utf-8") as file:
        return yaml.safe_load(file)


def line_of(file_path: str, path: str) -> int | None:
    """The line where the file at `file_path` writes the value a dotted `path` names, `None` when
    it does not write it.

        line_of("conf/payments.yml", "sincpro_payments_sdk.qr.timeout")   ->  12
    """
    with open(file_path, encoding="utf-8") as file:
        node = yaml.compose(file, Loader=yaml.SafeLoader)
    line = None
    for name in path.split("."):
        if not isinstance(node, yaml.MappingNode):
            return None
        found = next((pair for pair in node.value if pair[0].value == name), None)
        if found is None:
            return None
        key, node = found
        line = key.start_mark.line + 1
    return line
