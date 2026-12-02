"""Where each record of a file is: the line a CSV record starts on, whatever its cells span."""

from sincpro_framework.ddd import ImportFormat
from sincpro_framework.ddd.importing.reading import rows_of


def test_a_csv_record_is_placed_at_the_line_it_starts_on():
    content = b'name,body\nA,"<p>one</p>\n<p>two</p>\n<p>three</p>"\nB,x\n\nC,y\n'

    assert [row.at for row in rows_of(content, ImportFormat.CSV)] == [(2,), (5,), (7,)]


def test_a_csv_excel_saved_as_unicode_text_is_read_as_utf_16():
    content = "name\tbody\nPérez\tñandú\n".encode("utf-16")

    [row] = list(rows_of(content, ImportFormat.CSV))

    assert row.cells == {"name": "Pérez", "body": "ñandú"}
