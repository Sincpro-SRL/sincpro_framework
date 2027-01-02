"""A picture stored with its renditions (`ObjectStorage.put_image`, `PillowImages`): the original as it
came, each size re-encoded beside it — oriented, without the camera's metadata, never larger, its
transparency and its colours kept —, and what is not a picture refused with nothing stored."""

import io
import struct
from typing import Any

import pytest
from PIL import Image

from sincpro_framework.data_layer.object_storage import (
    ImageRefusal,
    ImageRefused,
    ImageSize,
    ObjectStorage,
)
from sincpro_framework.data_layer.object_storage.adapters.in_memory import InMemoryObjectStore
from sincpro_framework.data_layer.object_storage.adapters.pillow_images import PillowImages
from sincpro_framework.data_layer.object_storage.domain.images import rendition_key
from sincpro_framework.exceptions import ProgrammingError

ORIENTATION = 0x0112
GPS = 0x8825


def picture(
    width: int, height: int, format: str = "JPEG", mode: str = "RGB", **save: Any
) -> bytes:
    written = io.BytesIO()
    Image.new(mode, (width, height), "navy").save(written, format, **save)
    return written.getvalue()


def camera_data(*tags: tuple[int, int, int, bytes]) -> bytes:
    """EXIF written by hand — each tag as its number, its type, how many and its four bytes —: what a
    camera or an editor left, whether or not Pillow would write it so."""
    listed = b"".join(struct.pack("<HHI", *one[:3]) + one[3] for one in sorted(tags))
    return b"Exif\0\0II*\0" + struct.pack("<IH", 8, len(tags)) + listed + bytes(4)


def linear_grey_profile() -> bytes:
    """The smallest ICC profile of greys: its curve a straight line, so a middle grey (128) is as
    light as 188 is on a screen."""
    white = b"XYZ " + bytes(4) + struct.pack(">3i", 63190, 65536, 54061)
    curve = b"curv" + bytes(4) + struct.pack(">I", 0)
    tags = struct.pack(">I", 2)
    tags += b"wtpt" + struct.pack(">2I", 156, len(white))
    tags += b"kTRC" + struct.pack(">2I", 156 + len(white), len(curve))
    size = 128 + len(tags) + len(white) + len(curve)
    header = struct.pack(">I4sI4s4s4s", size, bytes(4), 0x02100000, b"mntr", b"GRAY", b"XYZ ")
    header += bytes(12) + b"acsp" + bytes(28) + struct.pack(">3i", 63190, 65536, 54061)
    return header.ljust(128, b"\0") + tags + white + curve


def storage(store: Any = None, **images: Any) -> ObjectStorage:
    return ObjectStorage(
        store or InMemoryObjectStore(), "secret", images=PillowImages(**images)
    )


def opened(files: ObjectStorage, key: str) -> Any:
    return Image.open(io.BytesIO(files.get(key)))


def test_the_original_is_kept_as_it_came_and_each_size_is_written_beside_it_as_webp():
    files = storage()
    sent = picture(4000, 3000)

    put = files.put_image("photos/01a1e.jpg", sent, "Directorio 2026.jpg")

    assert files.get("photos/01a1e.jpg") == sent
    assert put.original.metadata == {
        "filename": "Directorio 2026.jpg",
        "width": "4000",
        "height": "3000",
    }
    thumb, view = put.renditions["thumb"], put.renditions["view"]
    assert (thumb.key, thumb.content_type) == ("photos/01a1e@thumb.webp", "image/webp")
    assert opened(files, thumb.key).size == (320, 240)
    assert opened(files, view.key).size == (1280, 960)
    assert view.metadata == {
        "filename": "Directorio 2026@view.webp",
        "width": "1280",
        "height": "960",
    }


def test_a_rendition_is_never_larger_than_the_picture():
    put = storage().put_image("icons/logo.png", picture(200, 100, "PNG"), "logo.png")

    assert put.renditions["view"].metadata["width"] == "200"
    assert put.renditions["thumb"].metadata["height"] == "100"


def test_it_is_turned_as_the_camera_held_it_and_keeps_nothing_the_camera_wrote():
    exif = Image.Exif()
    exif[ORIENTATION] = 6  # the phone was held upright: the pixels are on their side
    exif[GPS] = {1: "S", 2: (16.0, 30.0, 0.0)}
    files = storage()

    put = files.put_image("photos/portrait.jpg", picture(400, 200, exif=exif), "retrato.jpg")
    thumb = opened(files, put.renditions["thumb"].key)

    assert (put.original.metadata["width"], put.original.metadata["height"]) == ("200", "400")
    assert thumb.size == (160, 320)
    assert dict(thumb.getexif()) == {}
    assert "exif" not in thumb.info


RESOLUTION_UNIT, IMAGE_DESCRIPTION, COPYRIGHT = 0x0128, 0x010E, 0x8298
UPRIGHT = (ORIENTATION, 3, 1, struct.pack("<I", 6))


@pytest.mark.parametrize(
    "mistaken",
    [
        (RESOLUTION_UNIT, 2, 1, b"abc\0"),
        (IMAGE_DESCRIPTION, 11, 1, b"abc\0"),
        (COPYRIGHT, 12, 1, bytes(4)),
        (GPS, 9, 1, b"\xff\xff\xff\xff"),
    ],
    ids=[
        "a unit that is a text",
        "a text that is a number",
        "a right that is one",
        "no place",
    ],
)
def test_camera_data_with_a_mistake_in_it_still_turns_the_picture(mistaken):
    """An editor that wrote one tag with the wrong type left the orientation where it was."""
    sent = picture(400, 200, exif=camera_data(UPRIGHT, mistaken))

    put = storage().put_image("photos/portrait.jpg", sent, "retrato.jpg")

    assert (put.original.metadata["width"], put.original.metadata["height"]) == ("200", "400")


@pytest.mark.parametrize("format", ["JPEG", "WEBP"])
def test_camera_data_nobody_can_read_leaves_the_picture_as_it_came(format):
    sent = picture(400, 200, format, exif=b"this is no camera data")

    put = storage().put_image("photos/x.jpg", sent, "x.jpg")

    assert (put.original.metadata["width"], put.original.metadata["height"]) == ("400", "200")


def test_a_photo_that_carries_its_own_preview_is_a_jpeg():
    """Cameras write a preview after the photo, and a phone its depth: an MPO, which is a JPEG with
    more pictures behind the first."""
    sent = io.BytesIO()
    preview = Image.new("RGB", (160, 120), "white")
    Image.new("RGB", (4000, 3000), "navy").save(
        sent, "MPO", save_all=True, append_images=[preview]
    )
    files = storage()

    put = files.put_image("photos/01a1e.jpg", sent.getvalue(), "DSC_0042.JPG")
    thumb = opened(files, put.renditions["thumb"].key)

    assert put.original.content_type == "image/jpeg"
    assert put.original.metadata["width"] == "4000"
    assert thumb.getpixel((160, 120)) == pytest.approx((0, 0, 128), abs=4)


def test_a_scan_of_sixteen_bits_a_pixel_keeps_its_greys():
    scan = Image.new("I;16", (400, 100))
    scan.putdata([65535 * column // 399 for _ in range(100) for column in range(400)])
    sent = io.BytesIO()
    scan.save(sent, "PNG")
    files = storage()

    put = files.put_image("photos/scan.png", sent.getvalue(), "escaneo.png")
    view = opened(files, put.renditions["view"].key).convert("L")

    greys = [view.getpixel((column, 50)) for column in (10, 100, 200, 390)]
    assert greys == pytest.approx([6, 64, 128, 249], abs=4)


def test_a_grey_photo_shows_the_greys_its_profile_says():
    sent = io.BytesIO()
    Image.new("L", (400, 100), 128).save(sent, "JPEG", icc_profile=linear_grey_profile())
    files = storage()

    put = files.put_image("photos/1950.jpg", sent.getvalue(), "fundadores.jpg")
    view = opened(files, put.renditions["view"].key)

    assert view.convert("L").getpixel((200, 50)) == pytest.approx(188, abs=4)


@pytest.mark.parametrize("mode", ["L", "CMYK"])
def test_a_profile_of_other_colours_never_travels_with_a_rendition(mode):
    """A rendition is RGB: the profile of a print, or of greys, says nothing of it."""
    sent = io.BytesIO()
    Image.new(mode, (40, 40)).save(sent, "JPEG", icc_profile=b"a profile nobody can read")
    files = storage()

    put = files.put_image("photos/afiche.jpg", sent.getvalue(), "afiche.jpg")

    assert "icc_profile" not in opened(files, put.renditions["thumb"].key).info


def test_a_jpeg_is_decoded_no_larger_than_its_renditions_need():
    """A phone's hundred megapixels are read already reduced; a PNG is decoded whole or not at all."""
    small = (ImageSize("card", 320),)
    files = storage(max_pixels=1_000_000)

    put = files.put_image("photos/a.jpg", picture(4000, 3000), "a.jpg", sizes=small)

    assert (put.original.metadata["width"], put.original.metadata["height"]) == (
        "4000",
        "3000",
    )
    assert put.renditions["card"].metadata["width"] == "320"
    with pytest.raises(ImageRefused) as refused:
        files.put_image("photos/a.png", picture(4000, 3000, "PNG"), "a.png", sizes=small)
    assert refused.value.reason is ImageRefusal.TOO_MANY_PIXELS


def test_a_transparent_picture_keeps_its_transparency():
    seal = Image.new("RGBA", (64, 64), (0, 0, 0, 0))  # clear, a navy square in its middle
    seal.paste((0, 0, 128, 255), (16, 16, 48, 48))
    sent = io.BytesIO()
    seal.save(sent, "PNG")
    files = storage()

    put = files.put_image("logos/sello.png", sent.getvalue(), "sello.png")
    thumb = opened(files, put.renditions["thumb"].key)

    assert thumb.mode == "RGBA"
    assert thumb.getpixel((0, 0))[3] == 0


def test_its_type_is_what_it_is_not_what_its_name_says():
    put = storage().put_image("photos/01a1e.jpg", picture(10, 10, "PNG"), "captura.jpg")

    assert put.original.content_type == "image/png"


def damaged_png() -> bytes:
    """A PNG whose pixels are said to be one byte long: what follows them is no part of a PNG."""
    sent = bytearray(picture(40, 40, "PNG"))
    length = sent.index(b"IDAT") - 4
    sent[length : length + 4] = struct.pack(">I", 1)
    return bytes(sent)


@pytest.mark.parametrize(
    ("sent", "images", "reason"),
    [
        (b"%PDF-1.7 a statute", {}, ImageRefusal.NOT_AN_IMAGE),
        (picture(40, 40)[:200], {}, ImageRefusal.NOT_AN_IMAGE),  # a broken body
        (damaged_png(), {}, ImageRefusal.NOT_AN_IMAGE),
        (picture(40, 40, "BMP"), {}, ImageRefusal.FORMAT_NOT_ALLOWED),
        (picture(100, 100), {"max_pixels": 1000}, ImageRefusal.TOO_MANY_PIXELS),
    ],
    ids=["a pdf", "a broken jpeg", "a damaged png", "a bmp", "too many pixels"],
)
def test_what_is_not_taken_as_a_picture_is_refused_and_nothing_is_stored(
    sent, images, reason
):
    files = storage(**images)

    with pytest.raises(ImageRefused) as refused:
        files.put_image("photos/x.jpg", sent, "x.jpg")

    assert refused.value.reason is reason
    assert list(files.keys()) == []


def test_more_bytes_than_a_picture_is_taken_with_are_refused_before_reading_it():
    files = storage()

    with pytest.raises(ImageRefused) as refused:
        files.put_image("photos/x.jpg", io.BytesIO(picture(400, 300)), "x.jpg", max_bytes=100)

    assert refused.value.reason is ImageRefusal.TOO_LARGE


class FailsOnView(InMemoryObjectStore):
    """A store that fails when the last rendition is written."""

    def put(self, key: str, *args: Any, **kwargs: Any) -> Any:
        if "@view" in key:
            raise ConnectionError("the bucket went away")
        return super().put(key, *args, **kwargs)


def test_a_store_that_fails_midway_keeps_none_of_it():
    files = storage(FailsOnView())

    with pytest.raises(ConnectionError):
        files.put_image("photos/01a1e.jpg", picture(400, 300), "Directorio.jpg")

    assert list(files.keys()) == []


def test_the_sizes_are_the_callers():
    put = storage().put_image(
        "photos/01a1e.jpg", picture(2000, 1000), "x.jpg", sizes=(ImageSize("card", 600),)
    )

    assert list(put.renditions) == ["card"]
    assert put.renditions["card"].metadata["width"] == "600"


def test_without_a_processor_there_is_no_picture_to_put():
    files = ObjectStorage(InMemoryObjectStore(), "secret")

    with pytest.raises(ProgrammingError, match="PillowImages"):
        files.put_image("photos/x.jpg", picture(10, 10), "x.jpg")


@pytest.mark.parametrize(
    ("key", "rendition"),
    [
        ("photos/01a1e.jpg", "photos/01a1e@thumb.webp"),
        ("a/b/c.tar.png", "a/b/c.tar@thumb.webp"),
        ("noextension", "noextension@thumb.webp"),
    ],
)
def test_a_rendition_lives_beside_its_picture(key, rendition):
    assert rendition_key(key, "thumb") == rendition
