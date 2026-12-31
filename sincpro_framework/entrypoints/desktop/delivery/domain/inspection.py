"""What a project says of itself once it is loaded."""

from pathlib import Path

from sincpro_framework.ddd.criteria.services.written import WrittenModule
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class PackedFolder(ImmutableDataTransferObject):
    """A folder that is found beside the modules, on the machine of a customer too."""

    folder: Path
    place: Path
    """Where it is from the root of the imports: `shop/migrations`."""


class Inspection(ImmutableDataTransferObject):
    """The project as its own Python sees it, on a data folder that was empty."""

    problems: tuple[str, ...] = ()
    """What would stop it, a sentence each."""
    migrations: tuple[PackedFolder, ...] = ()
    """The steps of every bounded context: files a pack does not see, because nobody imports
    them."""
    modules: tuple[str, ...] = ()
    """Everything it imported, by its name in the code or by one that was made up."""
    written: dict[str, WrittenModule] = {}
    """The conditions and the formulas of each module, which are read from their text: a pack has
    only what they were compiled to."""
