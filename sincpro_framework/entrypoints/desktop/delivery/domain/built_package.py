"""What a build made for one system, and what is known of it."""

from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class SignedFile(ImmutableDataTransferObject):
    """A file the installed programs download, and what says that it is ours."""

    file: str
    signature: str


class BuiltPackage(ImmutableDataTransferObject):
    """The files of one system for one version. `build` writes this beside them, so the steps that
    come after, on this machine or on another, know what they have.

        packages/4.0.0/darwin-aarch64.json
    """

    version: str
    platform: str
    """`windows-x86_64`, `darwin-aarch64`, `linux-x86_64`."""
    installers: tuple[str, ...]
    """The files a person opens the first time."""
    updates: dict[str, SignedFile] = {}
    """The ones the installed programs download, by the name each kind of installation asks for."""
    program: str
    """The checksum of the backend and the screens inside."""
    checksums: dict[str, str]
    """What each file was when it was built: another one is not the one that was tested."""
    is_draft: bool = False
    """It was built to be tried on the machine that built it: it is never released."""
    has_webdriver: bool = False
    """A test can drive its window, and so could anybody: it is never released."""
    is_tested: bool = False
    """The program opened as a customer has it, and every test of the project passed on it."""
