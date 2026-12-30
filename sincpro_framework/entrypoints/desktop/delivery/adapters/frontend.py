"""The screens as the files a browser opens, made by the frontend's own build."""

import re
import shutil
from html.parser import HTMLParser
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.tools import run_tool, tool

OUTSIDE = r"(?:https?:)?//[^\s\"')]+"
ASKED_BY_A_STYLE = re.compile(rf"(?:url\(|@import)\s*[\"']?({OUTSIDE})")
NOT_ASKED = {"canonical", "alternate"}
"""What a `link` may be and no browser brings."""


class _AskedByAPage(HTMLParser):
    """The addresses a page asks for as it opens, with nobody clicking."""

    def __init__(self) -> None:
        super().__init__()
        self.addresses: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        address = given.get("href") if tag == "link" else given.get("src")
        if address and given.get("rel") not in NOT_ASKED:
            self.addresses.append(address)


def asked_of_the_internet(screens: Path) -> list[str]:
    """The addresses of outside that a page or a style of `screens` asks for by itself.

    Context: whoever develops has internet, and never sees the font or the script that is missing on
    the machine of a customer.
    """
    found: set[str] = set()
    for page in screens.rglob("*.html"):
        asked = _AskedByAPage()
        asked.feed(page.read_text(encoding="utf-8", errors="replace"))
        found.update(address for address in asked.addresses if re.match(OUTSIDE, address))
    for style in screens.rglob("*.css"):
        found.update(ASKED_BY_A_STYLE.findall(style.read_text("utf-8", errors="replace")))
    return sorted(found)


def build_screens(project: Project) -> None:
    """Build the screens in `program/web`.

    1. Its packages, when nobody installed them: the exact ones of its lock.
    2. The command of the manifest, in the folder of the frontend.
    Final: the folder of before is replaced whole; one with no `index.html` is refused, because
    there is no Node on the machine of a customer to make the pages.
    """
    folder = project.path(project.manifest.frontend_folder)
    logs = project.work / "logs"
    has_lock = (folder / "package-lock.json").exists()
    if has_lock and not (folder / "node_modules").exists():
        run_tool([tool("npm"), "ci"], folder, logs / "frontend_packages.log")
    run_tool(project.manifest.frontend_command, folder, logs / "frontend.log")

    output = project.path(project.manifest.frontend_output)
    if not (output / "index.html").exists():
        raise exceptions.DeliveryRefused(
            f"{project.manifest.frontend_output} has no index.html after "
            f"`{project.manifest.frontend_command}`: the screens have to be static files, a "
            "single page application, and `frontend_output` the folder they are in"
        )
    web = project.program / "web"
    shutil.rmtree(web, ignore_errors=True)
    shutil.copytree(output, web)
