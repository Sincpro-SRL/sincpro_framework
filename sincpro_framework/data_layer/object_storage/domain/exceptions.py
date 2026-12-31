"""What object storage refuses: an object that is not there, one that already is, a publication that
does not open, a file that is not taken (`FileRefused`), or not as a picture, a URL that cannot be
fetched, and a storage that failed."""

from collections.abc import Collection

from sincpro_framework.common.failures import NextStep
from sincpro_framework.common.languages import text_in
from sincpro_framework.context import EntryConflict, use_context
from sincpro_framework.context.domain.keys import language_of
from sincpro_framework.data_layer.object_storage.domain.fetch import FetchRefusal
from sincpro_framework.data_layer.object_storage.domain.file_types import (
    FileRefusal,
    FileType,
)
from sincpro_framework.data_layer.object_storage.domain.images import ImageRefusal
from sincpro_framework.data_layer.object_storage.domain.publication import (
    Publication,
    Refusal,
)
from sincpro_framework.exceptions import (
    ClientError,
    ExternalServiceError,
    FailureKind,
    ProgrammingError,
    ServiceUnavailableError,
)
from sincpro_framework.problem import Problem

GONE = {
    "default": "The link ended or was used: ask for a new one — read the record again, or "
    "request another upload — and use it.",
    "es": "El enlace venció o ya se usó: pide uno nuevo — vuelve a leer el registro o solicita "
    "otra subida — y úsalo.",
}
"""The guidance of a publication that ended or was used up."""


class ObjectNotFound(ClientError):
    """No object is stored under the key asked."""

    failure_kind = FailureKind.NOT_FOUND


class ObjectAlreadyExists(ClientError):
    """A put `if_absent` found an object under its key — another writer came first."""

    failure_kind = FailureKind.CONFLICT


class PublicationRefused(ClientError):
    """A publication's id — or a signed link — that does not open its object, and why
    (`reason`). `publication` is the one refused when it is known (`EXPIRED`, `USED_UP`,
    `WRONG_ACCESS`): its key and metadata, to say what it was — "already uploaded:
    invoice.pdf" — or to go on with its object.

        PublicationRefused(Refusal.EXPIRED, …)   ->  410, reason PUBLICATION_EXPIRED,
                                                     next_step refresh_and_retry
        PublicationRefused(Refusal.FORGED, …)    ->  403, reason PUBLICATION_FORGED — as a bucket
                                                     answers a signature that does not match
    """

    failure_kind = FailureKind.PERMISSION_DENIED

    def __init__(
        self, reason: Refusal, message: str, publication: Publication | None = None
    ) -> None:
        """Say why, in the message and as `reason`, and which one when it is known. Every wire
        answers an unknown id as not found, and any other refusal as permission denied."""
        super().__init__(message)
        self.reason = reason
        self.publication = publication
        self.failure_kind: FailureKind = (
            FailureKind.NOT_FOUND
            if reason is Refusal.UNKNOWN
            else FailureKind.PERMISSION_DENIED
        )

    def refine_problem(self, problem: Problem) -> Problem:
        """Its refusal as the reason; one that ended or was used up is gone (`410`) — ask
        whoever gave it for a new one."""
        update: dict[str, object] = {"reason": f"PUBLICATION_{self.reason.value.upper()}"}
        if self.reason in (Refusal.EXPIRED, Refusal.USED_UP):
            update.update(
                status=410,
                next_step=NextStep.REFRESH_AND_RETRY,
                retryable=True,
                guidance=text_in(GONE, language_of(use_context())),
            )
        return problem.model_copy(update=update)


class FileRefused(ClientError):
    """A file not taken, and why (`reason`): empty, too large, or of a type not allowed —
    `found` is what its first bytes say it is, `None` when they say nothing; `allowed` and
    `max_bytes` what it was held to. Nothing of it is stored.

        FileRefused(FileRefusal.TOO_LARGE, …, max_bytes=10_485_760)
        ->  413, reason FILE_TOO_LARGE, "max_bytes": 10485760
        FileRefused(FileRefusal.TYPE_NOT_ALLOWED, …, FileType.PNG, [FileType.PDF])
        ->  422, reason FILE_TYPE_NOT_ALLOWED, "found": "image/png", "allowed": ["application/pdf"]
    """

    failure_kind = FailureKind.INVALID

    def __init__(
        self,
        reason: FileRefusal,
        message: str,
        found: FileType | None = None,
        allowed: Collection[FileType] = (),
        max_bytes: int | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.found = found
        self.allowed: list[FileType] = list(allowed)
        self.max_bytes = max_bytes

    def refine_problem(self, problem: Problem) -> Problem:
        """Its refusal as the reason, `413` when it is the size, and what the caller fixes the
        file by: the types allowed, the bytes allowed, what it was."""
        said: dict[str, object] = {}
        if self.found is not None:
            said["found"] = self.found.value
        if self.allowed:
            said["allowed"] = [one.value for one in self.allowed]
        if self.max_bytes is not None:
            said["max_bytes"] = self.max_bytes
        return problem.model_copy(
            update={
                "reason": f"FILE_{self.reason.value.upper()}",
                "status": 413 if self.reason is FileRefusal.TOO_LARGE else problem.status,
                "detail": str(self),
                "extensions": {**problem.extensions, **said},
            }
        )


class ImageRefused(ClientError):
    """A file sent as a picture that is not taken as one, and why (`reason`) — nothing of it is
    stored."""

    failure_kind = FailureKind.INVALID

    def __init__(self, reason: ImageRefusal, message: str) -> None:
        """Say why, in the message and as `reason`."""
        super().__init__(message)
        self.reason = reason


class FetchRefused(ClientError):
    """A URL given to fetch that breaks its rules, and why (`reason`) — refused before its bytes
    are read, or as soon as they break one; nothing of it is stored. `status` is what its
    server answered, when it answered."""

    failure_kind = FailureKind.INVALID

    def __init__(
        self, reason: FetchRefusal, url: str, message: str, status: int | None = None
    ) -> None:
        """Say why, in the message and as `reason`, of which `url`."""
        super().__init__(message)
        self.reason = reason
        self.url = url
        self.status = status


class FetchFailed(ServiceUnavailableError):
    """A URL that did not answer in its time, could not be reached, or whose server failed (5xx)
    — nothing of it is stored; asking again later may succeed. `status` is what its server
    answered, when it answered."""

    def __init__(self, url: str, message: str, status: int | None = None) -> None:
        """Say what failed, of which `url`."""
        super().__init__(message)
        self.url = url
        self.status = status
