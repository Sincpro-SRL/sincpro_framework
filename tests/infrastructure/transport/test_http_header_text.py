"""What an HTTP header carries is printable ASCII: a name or a sentence in Spanish keeps what a
header can say, and `Content-Disposition` keeps the whole name in its UTF-8 form."""

from sincpro_framework.infrastructure.transport.http import disposition, header_text


def test_header_text_drops_accents_and_leaves_out_what_would_split_a_header() -> None:
    assert header_text("inicie sesión, Ñandú") == "inicie sesion, Nandu"
    assert header_text("línea\r\nX-Injected: 1 ✓") == "lineaX-Injected: 1 "


def test_a_disposition_keeps_the_name_whole_and_an_ascii_one_for_old_clients() -> None:
    said = disposition("attachment", 'Órganos "2026" — ñ.xlsx')

    assert said.isascii()
    assert said == (
        'attachment; filename="Organos 2026  n.xlsx"; '
        "filename*=UTF-8''%C3%93rganos%20%222026%22%20%E2%80%94%20%C3%B1.xlsx"
    )
    assert (
        disposition("inline", "✓") == "inline; filename=\"file\"; filename*=UTF-8''%E2%9C%93"
    )
