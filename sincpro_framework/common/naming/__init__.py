"""What a registered class is known by — an event its `name`, any other DTO `context.Class` —, where
a class or a function is defined, the object a text names, how a type reads without its modules, how a
class is named where many are defined side by side, and the cases a name is written in on each wire.
"""

from sincpro_framework.common.naming.case import kebab, pascal, snake, upper_snake
from sincpro_framework.common.naming.definition_names import definition_names, free_name
from sincpro_framework.common.naming.imported_object import NamesNoObject, imported_object
from sincpro_framework.common.naming.qualified_name import qualified_name
from sincpro_framework.common.naming.registered_name import local_name, registered_name
from sincpro_framework.common.naming.type_name import type_name

__all__ = [
    "NamesNoObject",
    "definition_names",
    "free_name",
    "imported_object",
    "kebab",
    "local_name",
    "pascal",
    "qualified_name",
    "registered_name",
    "snake",
    "type_name",
    "upper_snake",
]
