"""Analytics reports as files: PDF, Excel and CSV.

Simple version: any analytics section, or a bundle of them (the weekly
business review, say), can be downloaded. Every file says whose it is, the
period, when it was made, the currency, the filters used, and any warnings
about missing data, so a printed copy cannot be mistaken for something it is
not. A file holds only what the person downloading it is allowed to see on
screen, because it is built from the same section the screen shows.

Technical version: `build(parts, meta, fmt)` takes section dictionaries and
writes them out. Money is converted from ngwee to kwacha with Decimal once,
here. Excel gets one sheet per table with real numbers; PDF gets headed
tables; CSV gets blocks separated by blank lines.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.analytics.periods import LUSAKA
from app.services.exports import GREEN, LIGHT, MEDIA

CURRENCY = "ZMW (kwacha)"


def _kwacha(ngwee) -> Decimal | None:
    return None if ngwee is None else (Decimal(ngwee) / 100).quantize(Decimal("0.01"))


def text_value(value, unit: str) -> str:
    if value is None:
        return "not available"
    if unit == "ngwee":
        k = _kwacha(value)
        return f"-K{abs(k):,.2f}" if k < 0 else f"K{k:,.2f}"
    if unit == "percent":
        return f"{value}%"
    if unit == "tenths_percent":
        return f"{Decimal(value) / 10}%"
    if unit == "minutes":
        return f"{value} min"
    if unit == "qty":
        return f"{Decimal(value) / 1000:,.3f}".rstrip("0").rstrip(".")
    if unit == "hours":
        return f"{value} h"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def number_value(value, unit: str):
    """What goes in a spreadsheet cell: numbers stay numbers."""
    if value is None:
        return None
    if unit == "ngwee":
        return float(_kwacha(value))
    if unit == "qty":
        return float(Decimal(value) / 1000)
    if unit == "tenths_percent":
        return float(Decimal(value) / 10)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return str(value)


def _blocks(section: dict) -> list[tuple[str, list[str], list[list], list[str], str]]:
    """(title, headings, rows, units, note) for each part of a section."""
    out = []
    kpis = [k for k in section.get("kpis", []) if not k.get("restricted")]
    if kpis:
        rows = []
        for k in kpis:
            ch = k.get("change") or {}
            rows.append([k["label"], (k["value"], k["unit"]), (k.get("previous"), k["unit"]),
                         f"{ch['percent']}%" if ch.get("percent") is not None else "", k.get("how", "")])
        out.append(("Key figures", ["Measure", "This period", "Comparison", "Change", "How it is worked out"],
                    rows, ["text", "*", "*", "text", "text"], ""))
    targets = section.get("progress") or section.get("targets") or []
    if targets:
        out.append(("Targets", ["Target", "Target value", "Actual", "Achieved", "On track"],
                    [[t["label"], (t["target"], t["unit"]), (t["actual"], t["unit"]),
                      f"{t['achieved']}%" if t["achieved"] is not None else "", "yes" if t["on_track"] else "no"]
                     for t in targets], ["text", "*", "*", "text", "text"], ""))
    for i in section.get("insights", []):
        out.append((f"Insight: {i['title']}", ["", ""],
                    [["What happened", i["what"]], ["Compared with", i["comparison"]], ["Why it matters", i["why"]],
                     ["Possible reasons (not conclusions)", "; ".join(i["hypotheses"])],
                     ["Suggested action", i["action"]], ["Priority", i["severity"]]]
                    + [[f["label"], text_value(f["value"], f["unit"])] for f in i["figures"]],
                    ["text", "text"], ""))
    for t in (section.get("tables") or {}).values():
        cols = t["columns"]
        out.append((t["title"], [c["label"] for c in cols],
                    [[(r.get(c["key"]), c["unit"]) for c in cols] for r in t["rows"]],
                    ["*"] * len(cols), t.get("note", "")))
    return out


def _header_lines(meta: dict) -> list[str]:
    lines = [f"Period: {meta['period']}", f"Comparison: {meta.get('compare') or 'none'}",
             f"Made: {datetime.now(LUSAKA):%d %b %Y, %H:%M} (Lusaka time)", f"Currency: {CURRENCY}",
             f"Made by: {meta['who']}"]
    if meta.get("filters"):
        lines.append(f"Filters: {meta['filters']}")
    return lines


def build(title: str, sections: list[dict], meta: dict, fmt: str) -> tuple[bytes, str, str]:
    warnings = []
    for s in sections:
        for w in s.get("warnings", []):
            if w["text"] not in warnings:
                warnings.append(w["text"])
    blocks = [b for s in sections for b in _blocks(s)]
    slug = "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-")
    name = f"green-buffet-{slug}-{datetime.now(LUSAKA):%Y%m%d}.{fmt}"
    if fmt == "csv":
        return _csv(title, blocks, meta, warnings), MEDIA["csv"], name
    if fmt == "xlsx":
        return _xlsx(title, blocks, meta, warnings), MEDIA["xlsx"], name
    return _pdf(title, blocks, meta, warnings), MEDIA["pdf"], name


def _cell_text(v):
    return text_value(*v) if isinstance(v, tuple) else ("" if v is None else str(v))


def _csv(title, blocks, meta, warnings) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([f"The Green Buffet: {title}"])
    for line in _header_lines(meta):
        w.writerow([line])
    for text in warnings:
        w.writerow([f"Data note: {text}"])
    for t, heads, rows, _, note in blocks:
        w.writerow([])
        w.writerow([t])
        if note:
            w.writerow([note])
        w.writerow(heads)
        for r in rows:
            w.writerow([number_value(*v) if isinstance(v, tuple) else v for v in r])
    return out.getvalue().encode("utf-8-sig")


def _xlsx(title, blocks, meta, warnings) -> bytes:
    book = Workbook()
    first = book.active
    first.title = "About"
    first.append([f"The Green Buffet: {title}"])
    first["A1"].font = Font(size=14, bold=True)
    for line in _header_lines(meta):
        first.append([line])
    first.append(["Money is in kwacha. 'not available' means the data was missing, not zero."])
    for text in warnings:
        first.append([f"Data note: {text}"])
    first.column_dimensions["A"].width = 110
    used = set()
    for t, heads, rows, _, note in blocks:
        name = "".join(c for c in t if c not in "[]:*?/\\")[:28] or "Table"
        base, n = name, 2
        while name in used:
            name = f"{base[:25]} {n}"
            n += 1
        used.add(name)
        sheet = book.create_sheet(name)
        sheet.append([t])
        sheet["A1"].font = Font(bold=True, size=12)
        if note:
            sheet.append([note])
        sheet.append(heads)
        hr = sheet.max_row
        for c in range(1, len(heads) + 1):
            cell = sheet.cell(row=hr, column=c)
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="ECF6E8")
        for r in rows:
            sheet.append([number_value(*v) if isinstance(v, tuple) else v for v in r])
            for c, v in enumerate(r, start=1):
                if isinstance(v, tuple) and v[1] == "ngwee" and v[0] is not None:
                    sheet.cell(row=sheet.max_row, column=c).number_format = '#,##0.00'
        for c in range(1, len(heads) + 1):
            sheet.column_dimensions[get_column_letter(c)].width = 18 if c > 1 else 30
        sheet.freeze_panes = sheet.cell(row=hr + 1, column=1)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def _pdf(title, blocks, meta, warnings) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title=title, author="The Green Buffet")
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontSize=16, textColor=GREEN, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=11.5, textColor=GREEN, spaceBefore=8, spaceAfter=3)
    quiet = ParagraphStyle("q", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#5d665e"))
    warn = ParagraphStyle("w", parent=styles["Normal"], fontSize=8.5, textColor=colors.HexColor("#8a5a00"))
    cell = ParagraphStyle("c", parent=styles["Normal"], fontSize=8, leading=10)
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    story = [Paragraph(f"The Green Buffet: {esc(title)}", h1)]
    story += [Paragraph(esc(line), quiet) for line in _header_lines(meta)]
    for text in warnings:
        story.append(Paragraph(f"Data note: {esc(text)}", warn))
    for t, heads, rows, _, note in blocks:
        part = [Paragraph(esc(t), h2)]
        if note:
            part.append(Paragraph(esc(note), quiet))
        data = [[Paragraph(f"<b>{esc(h)}</b>", cell) for h in heads]]
        for r in rows[:500]:
            data.append([Paragraph(esc(_cell_text(v)), cell) for v in r])
        if len(rows) > 500:
            data.append([Paragraph(f"… {len(rows) - 500} more rows in the Excel or CSV download", cell)]
                        + [""] * (len(heads) - 1))
        tbl = Table(data, repeatRows=1, hAlign="LEFT")
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("LINEBELOW", (0, 0), (-1, 0), 0.6, GREEN),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#e1e5dc")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        part.append(tbl)
        story.append(KeepTogether(part) if len(rows) < 25 else part[0])
        if len(rows) >= 25:
            story += part[1:]
        story.append(Spacer(1, 3 * mm))
    doc.build(story)
    return buf.getvalue()
