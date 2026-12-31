"""A language by its tag (BCP 47), and which of a text's languages answers one (RFC 4647)."""

import pytest

from sincpro_framework.common.languages import language_tag, text_in

INVOICE = {"default": "Invoice", "es": "Factura", "zh-Hant": "發票"}


@pytest.mark.parametrize(
    ("given", "written"),
    [
        ("es-BO", "es-BO"),
        ("es_bo", "es-BO"),
        ("ES-bo", "es-BO"),
        ("zh-hant-tw", "zh-Hant-TW"),
        ("es-419", "es-419"),
        ("DEFAULT", "default"),
    ],
)
def test_a_tag_is_written_as_bcp_47_writes_it_whatever_it_came_as(given, written):
    assert language_tag(given) == written


@pytest.mark.parametrize(
    ("tag", "text"),
    [
        ("es", "Factura"),
        ("es-BO", "Factura"),
        ("es_bo", "Factura"),
        ("zh-Hant-TW", "發票"),
        ("zh-Hans", "Invoice"),
        ("fr", "Invoice"),
        (None, "Invoice"),
        ("", "Invoice"),
    ],
)
def test_a_text_is_the_one_of_the_nearest_language_and_else_the_default(tag, text):
    assert text_in(INVOICE, tag) == text


def test_the_tag_of_an_extension_is_cut_with_its_letter():
    """`en-x-legal` falls back to `en`: `en-x` alone says nothing."""
    assert (
        text_in({"default": "Invoice", "en": "Bill", "en-x": "never"}, "en-x-legal") == "Bill"
    )


def test_a_text_with_no_language_that_answers_is_empty():
    assert text_in({"es": "Factura"}, "fr") == ""
