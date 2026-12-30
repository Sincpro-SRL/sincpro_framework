"""The screens as the files a browser opens, made by the frontend's own build."""

import shutil

from sincpro_framework.desktop.delivery.domain import exceptions
from sincpro_framework.desktop.delivery.domain.project import Project
from sincpro_framework.desktop.delivery.infrastructure.tools import run_tool, tool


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
