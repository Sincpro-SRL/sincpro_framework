"""What a registered class is known by — an event its `name`, any other DTO `context.Class` —, how
a type reads without its modules, and the cases a name is written in on each wire."""

from sincpro_framework.common.naming.case import kebab, pascal, snake, upper_snake
from sincpro_framework.common.naming.registered_name import local_name, registered_name
from sincpro_framework.common.naming.type_name import type_name

__all__ = [
    "kebab",
    "local_name",
    "pascal",
    "registered_name",
    "snake",
    "type_name",
    "upper_snake",
]
