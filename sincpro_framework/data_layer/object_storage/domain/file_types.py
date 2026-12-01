"""`FileType`: what a file IS, told by its first bytes (its magic number), never by its name nor by
the `Content-Type` a client sent — the MIME sniffing of the WHATWG standard, for the formats an
upload is usually limited to.

    sniff(b"%PDF-1.7 ...")                     ->  FileType.PDF
    sniff(b"\\x89PNG\\r\\n\\x1a\\n...")             ->  FileType.PNG
    sniff(b"PK\\x03\\x04...word/document.xml")   ->  FileType.DOCX
    sniff(b"name,total\\n...")                 ->  None: text has no signature
    FileType.PDF == "application/pdf"          its value is its MIME type, what a store is told

Context: a name and a `Content-Type` are what the client says; a `.jpg` that is an executable is
still an executable. The first `SNIFF_BYTES` decide. Text formats — CSV, JSON, plain text, SVG —
have no signature: they answer `None`, and a project judges them by parsing them. An Office file
(DOCX, XLSX, PPTX) is a ZIP whose first entries name its parts; one whose parts come later reads as
`ZIP`.
"""

from enum import StrEnum

SNIFF_BYTES = 8192
"""How many first bytes `sniff` reads: enough for an Office file's first entries."""

_OFFICE = b"[Content_Types].xml"


class FileType(StrEnum):
    """A format told by its signature — its value the MIME type it is stored with."""

    PDF = "application/pdf"
    PNG = "image/png"
    JPEG = "image/jpeg"
    GIF = "image/gif"
    WEBP = "image/webp"
    AVIF = "image/avif"
    HEIC = "image/heic"
    MP4 = "video/mp4"
    QUICKTIME = "video/quicktime"
    WEBM = "video/webm"
    MP3 = "audio/mpeg"
    WAV = "audio/wav"
    OGG = "audio/ogg"
    ZIP = "application/zip"
    DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


class FileRefusal(StrEnum):
    """Why a file is not taken."""

    EMPTY = "empty"
    """No bytes at all."""
    TOO_LARGE = "too_large"
    """Past the bytes allowed."""
    TYPE_NOT_ALLOWED = "type_not_allowed"
    """Its signature is none of the types allowed — or it has none."""


def _iso_media(head: bytes) -> FileType | None:
    """An ISO base media file (`ftyp` box) by its major brand: AVIF, HEIC, QuickTime or MP4."""
    brand = head[8:12]
    if brand in (b"avif", b"avis"):
        return FileType.AVIF
    if brand in (b"heic", b"heix", b"heim", b"heis", b"hevc", b"mif1", b"msf1"):
        return FileType.HEIC
    if brand == b"qt  ":
        return FileType.QUICKTIME
    return FileType.MP4


def _zip(head: bytes) -> FileType:
    """A ZIP, or the Office file its first entries say it is."""
    if _OFFICE not in head:
        return FileType.ZIP
    for part, office in ((b"word/", FileType.DOCX), (b"xl/", FileType.XLSX)):
        if part in head:
            return office
    return FileType.PPTX if b"ppt/" in head else FileType.ZIP


def sniff(head: bytes) -> FileType | None:
    """The type the first bytes of a file say it is — `None` when they match no signature.

    1. Fixed signatures at the start: PDF, PNG, JPEG, GIF, OGG, MP3 with an ID3 tag.
    2. Containers told by an inner mark: RIFF (WEBP, WAV), ISO media (`ftyp` at 4), EBML
       (WEBM only when its doctype says `webm`), ZIP (and the Office file it may be).
    3. An MP3 without a tag, by its frame sync.
    Final: none of them — `None`.
    """
    starts = (
        (b"%PDF-", FileType.PDF),
        (b"\x89PNG\r\n\x1a\n", FileType.PNG),
        (b"\xff\xd8\xff", FileType.JPEG),
        (b"GIF87a", FileType.GIF),
        (b"GIF89a", FileType.GIF),
        (b"OggS", FileType.OGG),
        (b"ID3", FileType.MP3),
    )
    for signature, found in starts:
        if head.startswith(signature):
            return found
    if head.startswith(b"RIFF") and head[8:12] in (b"WEBP", b"WAVE"):
        return FileType.WEBP if head[8:12] == b"WEBP" else FileType.WAV
    if head[4:8] == b"ftyp":
        return _iso_media(head)
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return FileType.WEBM if b"webm" in head[:64] else None
    if head.startswith(b"PK\x03\x04"):
        return _zip(head)
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return FileType.MP3
    return None
