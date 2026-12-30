"""A product opened from nothing, and closed: the same steps under the window and in a console."""

import importlib
import os
import traceback
from collections.abc import Callable
from threading import Timer

from sincpro_framework.entrypoints.desktop.core.adapters.database_copies import (
    failure_code_of,
)
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.contract import (
    BackendState,
    Failed,
    FailureCode,
    Preparing,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import Installation
from sincpro_framework.entrypoints.desktop.core.entrypoint.application import (
    DesktopApplication,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.error_numbers import (
    number_every_execution,
    numbered,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.program_log import write_log_to
from sincpro_framework.entrypoints.desktop.core.services.backend import Backend
from sincpro_framework.entrypoints.desktop.core.services.backups import DesktopBackups
from sincpro_framework.entrypoints.desktop.core.services.installation import (
    prepare_installation,
)
from sincpro_framework.sincpro_logger import logger

TIME_TO_END = 10.0
"""Seconds a program has to end once it was asked. The runtime waits the same."""


def _declared(target: str) -> DesktopApplication:
    """The application `module:name` names, its module imported."""
    module, _, name = target.partition(":")
    return getattr(importlib.import_module(module), name)


def _is_of_the_settings(error: BaseException) -> bool:
    """Whether it was raised while a settings file was read, whoever asked for it."""
    return any(
        frame.f_globals.get("__name__", "").startswith("sincpro_framework.settings")
        for frame, _ in traceback.walk_tb(error.__traceback__)
    )


def _reason(error: Exception) -> Failed:
    """Why a start failed, by the error that ended it."""
    if isinstance(error, exceptions.StartRefused):
        return error.failed
    if isinstance(error, exceptions.BackupRefused):
        return Failed(code=FailureCode.BACKUP_REFUSED, message=str(error))
    if _is_of_the_settings(error):
        said = "\n".join(getattr(error, "__notes__", [])) or str(error)
        return Failed(code=FailureCode.CONFIGURATION_INVALID, message=said)
    return Failed(
        code=failure_code_of(error, FailureCode.COULD_NOT_START),
        message=f"{type(error).__name__}: {error}",
    )


def _failure(error: Exception, trace_id: str | None, installation: Installation) -> Failed:
    """What the runtime is told about an error of the start: the reason, its number and, when the
    data cannot be read, the backup there is."""
    failed = _reason(error)
    backup = None
    if failed.code == FailureCode.DATA_IS_DAMAGED:
        folders, facts = DesktopFolders(data=installation.data_folder), installation.facts
        backup = DesktopBackups(folders, facts.identifier, facts.version).at_hand()
    return failed.model_copy(update={"trace_id": trace_id, "backup": backup})


def open_backend(
    installation: Installation,
    say: Callable[[BackendState], None],
    on_the_console: bool = False,
) -> Backend | None:
    """Open the product: its backend, or `None` once `failed` was said.

    1. Somewhere to write what happens, and a number for it.
    2. The folders and the settings, before any module of the project is imported.
    3. The project's `DesktopApplication`, loaded and opened: its data, its loops, its API.
    Final: `ready`. When a step fails, what was opened is closed, the error is in the log and the
    runtime is told its number.
    """
    say(Preparing())
    number_every_execution()
    with numbered("start") as trace_id:
        backend = None
        try:
            write_log_to(DesktopFolders(data=installation.data_folder).logs, on_the_console)
            prepare_installation(installation)
            facts = installation.facts
            logger.info(f"{facts.name} {facts.version} starts on {installation.data_folder}")
            application = _declared(facts.backend)
            backend = application.backend(installation)
            ready = backend.open(say)
        except Exception as error:
            logger.exception("the program did not start")
            if backend is not None:
                backend.close()
            say(_failure(error, trace_id, installation))
            return None
    say(ready)
    return backend


def end_in_time(code: int) -> None:
    """End this process with `code` in a few seconds, however busy it is.

    Context: what a project does in a loop, or a thread of its own, may never return. The runtime
    would end it, but it is not there when it was killed, and a program nobody sees would hold the
    data and the port.
    """
    watching = Timer(TIME_TO_END, os._exit, (code,))
    watching.daemon = True
    watching.start()
