"""`PillowImages`: the `ImageProcessor` that reads and encodes pictures in-process with Pillow — the
`images` extra (`pip install sincpro-framework[images]`).

    storage = ObjectStorage(store, secret, images=PillowImages())
    PillowImages(max_pixels=60_000_000, quality=85)        a larger picture, a finer encoding
    PillowImages(formats=frozenset({"JPEG", "PNG"}))       only what a camera and a screenshot give

Context: what the industry does with a picture it is sent, in the order it matters:
1. it refuses what it will not decode — not a picture, a format not taken, more pixels than it
   decodes (`max_pixels`: a few kilobytes can claim gigapixels and take the process's memory); a
   JPEG is decoded already reduced, so a phone's hundred megapixels fit;
2. it turns it as the camera held it (EXIF orientation) — a phone's portrait stays a portrait;
3. it brings it to the colours a screen shows — a poster made for print, a grey photo, a scan of
   sixteen bits a pixel —, so a rendition looks as the picture does;
4. it writes each rendition anew, WebP, at most `max_side` a side and never larger than the
   picture, its transparency kept, its colour profile kept (a phone's Display P3) and nothing
   else of what the camera wrote — the place it was taken, the device, the time.
Animated pictures are rendered from their first frame. The original is not touched here: whoever
stores it keeps it as it came.
"""

import io
import struct
from collections.abc import Sequence
from typing import Any

from sincpro_framework.data_layer.object_storage.domain.exceptions import ImageRefused
from sincpro_framework.data_layer.object_storage.domain.images import (
    ImageRefusal,
    ImageSize,
    Processed,
    Rendered,
)

FORMATS = frozenset({"JPEG", "PNG", "WEBP", "GIF"})
"""What is taken by default: what a camera, a screenshot and the web give."""

MAX_PIXELS = 40_000_000
"""Forty megapixels decoded, short of what would take a worker's memory. A JPEG is decoded reduced
to what its renditions need: what counts is that, not what the camera took."""

ORIENTATION = 0x0112
"""The EXIF tag that says how the camera was held."""

TURNS = {
    2: "FLIP_LEFT_RIGHT",
    3: "ROTATE_180",
    4: "FLIP_TOP_BOTTOM",
    5: "TRANSPOSE",
    6: "ROTATE_270",
    7: "TRANSVERSE",
    8: "ROTATE_90",
}
"""What stands each orientation upright, as Pillow names it (`Image.Transpose`); 1 already is."""


class PillowImages:
    """Pictures read and encoded with Pillow, in-process."""

    def __init__(
        self,
        max_pixels: int = MAX_PIXELS,
        quality: int = 80,
        formats: frozenset[str] = FORMATS,
    ) -> None:
        """`max_pixels` the most it decodes; `quality` the WebP quality of each rendition, 0 to
        100; `formats` what it takes, as Pillow names them (`JPEG`, `PNG`, `WEBP`, `GIF`…)."""
        # Imported here: the `images` extra is needed by whoever processes pictures, no one else.
        from PIL import Image, ImageCms

        self.image: Any = Image
        self.colours: Any = ImageCms
        self.max_pixels = max_pixels
        self.quality = quality
        self.formats = formats

    def _opened(self, data: bytes, side: int) -> tuple[Any, tuple[int, int], str]:
        """The picture in `data`, decoded to be shown at most `side` a side, with its size in
        pixels and its format as it was sent — refused when it is not one, not taken, or has more
        pixels than this decodes, before decoding them.

        1. Its header read: nothing a picture is read from is `NOT_AN_IMAGE`.
        2. Its format, from the header alone. A photo with its preview or its depth behind it (an
           MPO: what cameras and phones write) is the JPEG it starts with.
        3. A JPEG is decoded at the half, the quarter or the eighth that still holds `side`.
        4. What is left to decode, refused before a pixel is decoded.
        Final: decoded, unless its body is broken: `NOT_AN_IMAGE` too.
        """
        try:
            picture = self.image.open(io.BytesIO(data))
        except self.image.DecompressionBombError as bomb:
            raise ImageRefused(ImageRefusal.TOO_MANY_PIXELS, str(bomb)) from bomb
        except (self.image.UnidentifiedImageError, OSError) as unread:
            raise ImageRefused(
                ImageRefusal.NOT_AN_IMAGE, "the file is not a picture"
            ) from unread
        sent_as = "JPEG" if picture.format == "MPO" else picture.format
        if sent_as not in self.formats:
            raise ImageRefused(
                ImageRefusal.FORMAT_NOT_ALLOWED,
                f"{sent_as} is not taken: {', '.join(sorted(self.formats))}",
            )
        size = picture.size
        picture.draft(None, (side, side))
        if picture.width * picture.height > self.max_pixels:
            raise ImageRefused(
                ImageRefusal.TOO_MANY_PIXELS,
                f"{size[0]}×{size[1]} is more than {self.max_pixels} pixels",
            )
        try:
            picture.load()
        except (OSError, SyntaxError) as broken:
            raise ImageRefused(ImageRefusal.NOT_AN_IMAGE, "the picture is broken") from broken
        return picture, size, sent_as

    def _upright(self, picture: Any) -> Any:
        """`picture` turned as the camera held it, by its EXIF; as it came when that cannot be read.

        Context: only this one tag is read, and none is written again: an editor leaves others
        with a type they do not have, and the picture is turned all the same.
        """
        try:
            turn = TURNS.get(picture.getexif().get(ORIENTATION))
        except (OSError, SyntaxError, TypeError, ValueError, struct.error):
            return picture
        return picture if turn is None else picture.transpose(self.image.Transpose[turn])

    def _on_screen(self, picture: Any) -> Any:
        """`picture` in the colours a screen shows — RGB, its transparency kept —, its profile
        in `info` only when it is of those colours.

        1. A scan of sixteen bits a pixel is brought to eight: cut at 255, it would be white.
        2. The inks of a print, or greys, with their profile: turned by it into a screen's.
        Final: anything else converted. A profile of other colours is let go; an RGB one stays (a
        phone's Display P3).
        """
        if picture.mode.startswith("I"):
            picture = picture.point(lambda level: level / 256).convert("L")
        clear = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
        profile = picture.info.get("icc_profile")
        if profile and picture.mode in ("CMYK", "L") and not clear:
            try:
                return self.colours.profileToProfile(
                    picture,
                    self.colours.ImageCmsProfile(io.BytesIO(profile)),
                    self.colours.createProfile("sRGB"),
                    outputMode="RGB",
                )
            except (OSError, self.colours.PyCMSError):
                pass  # a profile nobody can read: the colours as they are
        shown = picture.convert("RGBA" if clear else "RGB")
        if picture.mode in ("CMYK", "L", "LA", "1"):
            shown.info.pop("icc_profile", None)
        return shown

    def _rendered(self, picture: Any, size: ImageSize) -> Rendered:
        """`picture` at most `size.max_side` a side, never larger, as WebP — its transparency
        and colour profile kept, nothing else of its metadata."""
        rendition = picture.copy()
        rendition.thumbnail((size.max_side, size.max_side), self.image.Resampling.LANCZOS)
        written = io.BytesIO()
        profile = picture.info.get("icc_profile")
        rendition.save(
            written,
            format="WEBP",
            quality=self.quality,
            method=4,
            **({} if profile is None else {"icc_profile": profile}),
        )
        return Rendered(written.getvalue(), "image/webp", rendition.width, rendition.height)

    def processed(self, data: bytes, sizes: Sequence[ImageSize]) -> Processed:
        """`data` read as a picture and encoded at each of `sizes` — see the module."""
        side = max((size.max_side for size in sizes), default=1)
        picture, sent, sent_as = self._opened(data, side)
        upright = self._upright(picture)
        width, height = sent if upright.size == picture.size else sent[::-1]
        shown = self._on_screen(upright)
        return Processed(
            width=width,
            height=height,
            content_type=self.image.MIME.get(sent_as, "application/octet-stream"),
            renditions={size.name: self._rendered(shown, size) for size in sizes},
        )
