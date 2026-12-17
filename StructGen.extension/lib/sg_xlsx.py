# -*- coding: utf-8 -*-
"""
sg_xlsx.py - StructGen: write a small .xlsx file with plain Python.

IronPython in pyRevit has no Excel library, so this writes the Office Open
XML parts directly into a zip (stored, no compression needed). Enough for
schedules: several sheets, text, numbers, formulas, bold headings, column
widths, a frozen heading row.

    write(path, [{"name": "Beams", "rows": rows, "widths": [10, 30, ...],
                  "bold_rows": [0], "freeze": 1}, ...])

A cell value is a number (int/float), a string, or a formula string that
starts with "=" (Excel works it out when the file opens).
"""
from __future__ import division
import zipfile

try:
    unicode
except NameError:                     # Python 3
    unicode = str


def _col(n):
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def ref(row, col):
    """Cell reference, 0-based row and column -> 'B3'."""
    return "%s%d" % (_col(col), row + 1)


def _esc(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _cell(r, c, v, style):
    a = ref(r, c)
    st = ' s="%d"' % style if style else ""
    if v is None or v == "":
        return '<c r="%s"%s/>' % (a, st)
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, (int, float)):
        return '<c r="%s"%s><v>%s</v></c>' % (a, st, repr(float(v)) if isinstance(v, float) else v)
    v = unicode(v)
    if v.startswith("="):
        return '<c r="%s"%s><f>%s</f></c>' % (a, st, _esc(v[1:]))
    return '<c r="%s"%s t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (a, st, _esc(v))


def _sheet_xml(sheet):
    rows = sheet["rows"]
    bold = set(sheet.get("bold_rows", []))
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
    freeze = sheet.get("freeze", 0)
    if freeze:
        out.append('<sheetViews><sheetView workbookViewId="0"><pane ySplit="%d" topLeftCell="%s" '
                   'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
                   % (freeze, ref(freeze, 0)))
    widths = sheet.get("widths")
    if widths:
        out.append("<cols>")
        for i, w in enumerate(widths):
            out.append('<col min="%d" max="%d" width="%s" customWidth="1"/>' % (i + 1, i + 1, w))
        out.append("</cols>")
    out.append("<sheetData>")
    two_dp = set(sheet.get("two_dp_cols", []))
    for r, row in enumerate(rows):
        cells = []
        for c, v in enumerate(row):
            style = 1 if r in bold else (2 if c in two_dp and r not in bold else 0)
            cells.append(_cell(r, c, v, style))
        out.append('<row r="%d">%s</row>' % (r + 1, "".join(cells)))
    out.append("</sheetData></worksheet>")
    return "".join(out)


STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
          '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.00"/></numFmts>'
          '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
          '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
          '<fills count="2"><fill><patternFill patternType="none"/></fill>'
          '<fill><patternFill patternType="gray125"/></fill></fills>'
          '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
          '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
          '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
          '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
          '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
          '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/>'
          '</cellStyles></styleSheet>')


def write(path, sheets):
    """Write the workbook. Returns path."""
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
          '<sheets>']
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, sh in enumerate(sheets):
        n = i + 1
        ct.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/'
                  'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' % n)
        wb.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (_esc(sh["name"][:31]), n, n))
        rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/'
                    '2006/relationships/worksheet" Target="worksheets/sheet%d.xml"/>' % (n, n))
    rels.append('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/'
                '2006/relationships/styles" Target="styles.xml"/>' % (len(sheets) + 1))
    # calcPr comes after <sheets> in the schema order
    wb.append('</sheets><calcPr fullCalcOnLoad="1"/></workbook>')
    ct.append("</Types>")
    rels.append("</Relationships>")
    root = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    z = zipfile.ZipFile(path, "w", zipfile.ZIP_STORED)
    try:
        def put(name, text):
            if isinstance(text, unicode):
                text = text.encode("utf-8")
            z.writestr(name, text)
        put("[Content_Types].xml", "".join(ct))
        put("_rels/.rels", root)
        put("xl/workbook.xml", "".join(wb))
        put("xl/_rels/workbook.xml.rels", "".join(rels))
        put("xl/styles.xml", STYLES)
        for i, sh in enumerate(sheets):
            put("xl/worksheets/sheet%d.xml" % (i + 1), _sheet_xml(sh))
    finally:
        z.close()
    return path
