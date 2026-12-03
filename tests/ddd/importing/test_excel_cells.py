"""An Excel sheet's empty cells, as other programs write them: an empty value is no value."""

import io
import zipfile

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
            f'<styleSheet xmlns="{MAIN}"><cellXfs count="1"><xf numFmtId="0"/></cellXfs>'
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
