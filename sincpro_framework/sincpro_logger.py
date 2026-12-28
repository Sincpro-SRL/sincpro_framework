"""Logger module for framework."""

import logging

import structlog
from sincpro_log import configure_global_logging, create_logger, ignore_callsite_of
from sincpro_log.logger import LoggerProxy

from .sincpro_conf import settings

# The bus logs on behalf of whoever executed the DTO: its lines name that caller, not bus.py.
ignore_callsite_of("sincpro_framework")

configure_global_logging(
    settings.sincpro_framework_log_level,
    backend=settings.sincpro_framework_log_backend,
    file_path=settings.sincpro_framework_log_file_path,
)


def is_logger_in_debug() -> bool:
    """Check if the logger is in debug mode."""
    return settings.sincpro_framework_log_level == "DEBUG"


def writes_debug(log: object) -> bool:
    """Whether `log` writes a DEBUG line as the process's log is configured now, by the framework's
    settings or by the project.

        writes_debug(bus.logger)   ->  False      the log is at INFO

    Asked before gathering what a line says, where that costs more than the line: a DEBUG line per
    SQL statement. What is known is the level of `sincpro_log`'s loggers; any other logger, and a
    log configured with a class that does not say its level, is taken as one that writes."""
    if not isinstance(log, LoggerProxy):
        return True
    enabled = getattr(structlog.get_logger(), "is_enabled_for", None)
    return enabled is None or enabled(logging.DEBUG)


logger: LoggerProxy = create_logger("sincpro_framework")

__all__ = [
    "create_logger",
    "configure_global_logging",
    "settings",
    "logger",
    "is_logger_in_debug",
    "writes_debug",
]
