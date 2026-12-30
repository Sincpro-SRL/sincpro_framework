"""The project's file: the document as written."""

from typing import Any

import yaml


def load_yaml_file(file_path: str) -> dict[str, Any]:
    """The YAML file at `file_path`, parsed with `safe_load` — no tag of the file builds a
    Python object. It is read as UTF-8 on every system: Windows' own default is another one. A file
    saved in another encoding is refused with the line that says so.

        load_yaml_file("conf/payments.yml")   ->  {"sincpro_payments_sdk": {"qr": {...}}}
    """
    try:
        with open(file_path, encoding="utf-8") as file:
            return yaml.safe_load(file)
    except UnicodeDecodeError as error:
        with open(file_path, encoding="utf-8", errors="replace") as file:
            line = next(number for number, text in enumerate(file, 1) if "\ufffd" in text)
        error.add_note(f"{file_path}, line {line}: it is not saved as UTF-8")
        raise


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
