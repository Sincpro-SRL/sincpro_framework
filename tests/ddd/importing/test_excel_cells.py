"""An Excel sheet as other programs write it: an empty value is no value, a number under a day's
format may be no day, and a file that is no workbook is refused whatever is inside."""

import io
import zipfile

import pytest

from sincpro_framework.ddd.exceptions import InvalidValue
from sincpro_framework.ddd.importing.excel import sheet_rows

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _workbook(sheet: str) -> bytes:
    parts = {
        "xl/workbook.xml": (
            f'<workbook xmlns="{MAIN}" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Registro" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>'
            "</Relationships>"
        ),
        "xl/styles.xml": (
            f'<styleSheet xmlns="{MAIN}"><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs>'
            "</styleSheet>"
        ),
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{MAIN}"><sheetData>{sheet}</sheetData></worksheet>',
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def test_a_styled_empty_cell_and_a_formula_without_its_value_read_as_empty():
    """LibreOffice and openpyxl write a styled empty cell as `<c s="0" t="n"></c>`; a formula
    whose cached value was dropped keeps `<v></v>`. Neither is a number: both are empty."""
    content = _workbook(
        '<row r="1"><c r="A1" t="inlineStr"><is><t>name</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>middle</t></is></c>'
        '<c r="C1" t="inlineStr"><is><t>user</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Hilarion</t></is></c>'
        '<c r="B2" s="0" t="n"></c>'
        '<c r="C2"><f>UPPER(A2)</f><v></v></c></row>'
    )

    _, rows = sheet_rows(content)

    assert [values for _, values in rows] == [
        ["name", "middle", "user"],
        ["Hilarion", None, None],
    ]


def test_a_number_no_calendar_reaches_stays_the_number_it_is():
    """A column of telephones somebody formatted as days: Excel fills the cell with «####»."""
    content = _workbook(
        '<row r="1"><c r="A1" s="1"><v>46082</v></c><c r="B1" s="1"><v>70011122</v></c></row>'
    )

    _, rows = sheet_rows(content)

    assert [[str(value) for value in values] for _, values in rows] == [
        ["2026-03-01 00:00:00", "70011122"]
    ]


def _without_a_workbook() -> bytes:
    """A Word document: a zip too."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", "<w/>")
    return buffer.getvalue()


@pytest.mark.parametrize(
    "content",
    [
        _without_a_workbook(),
        _workbook("<row r='1'><c r='A1'><v>1</c></row>"),
        _workbook('<row r="1"><c r="A1" t="s"><v>7</v></c></row>'),
        _workbook('<row r="1"><c r="A1"><v>12</v></c></row>').replace(b"<v>12", b"<v>13"),
        _workbook("")[:-40],
    ],
    ids=["a word document", "broken XML", "a text that is not there", "damaged", "cut short"],
)
def test_a_file_that_is_no_workbook_is_refused_whatever_is_inside(content):
    with pytest.raises(InvalidValue, match="not an Excel workbook"):
        _, rows = sheet_rows(content)
        list(rows)
