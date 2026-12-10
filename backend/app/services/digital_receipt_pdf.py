"""Customer-facing receipt PDF. All financial values come from the saved sale."""
from io import BytesIO
from base64 import b64decode
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.utils import ImageReader
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, Table, TableStyle
from reportlab.pdfgen import canvas


def money(ngwee):
    n = int(ngwee)
    return f"{'-' if n < 0 else ''}K{abs(n)//100:,}.{abs(n)%100:02d}"


def make_pdf(receipt):
    width = 80 * mm
    margin = 5 * mm
    inner = width - 2 * margin
    normal = ParagraphStyle("receipt", fontName="Helvetica", fontSize=9, leading=12)
    center = ParagraphStyle("center", parent=normal, alignment=1)
    title = ParagraphStyle("title", parent=center, fontName="Helvetica-Bold", fontSize=13, leading=17)
    right = ParagraphStyle("right", parent=normal, alignment=2)
    bold = ParagraphStyle("bold", parent=normal, fontName="Helvetica-Bold", fontSize=11, leading=15)
    blocks = []

    def p(value, style=normal):
        return Paragraph(escape(str(value or "")), style)

    def line(value, style=normal):
        blocks.append(p(value, style))

    def pair(label, value, emphasize=False):
        style = bold if emphasize else normal
        t = Table([[p(label, style), p(value, right)]], colWidths=[inner * .57, inner * .43])
        t.setStyle(TableStyle([("VALIGN", (0,0), (-1,-1), "TOP"), ("LEFTPADDING",(0,0),(-1,-1),0),
                               ("RIGHTPADDING",(0,0),(-1,-1),0), ("TOPPADDING",(0,0),(-1,-1),2),
                               ("BOTTOMPADDING",(0,0),(-1,-1),2)]))
        blocks.append(t)

    logo_bytes = b64decode(Path(__file__).with_name("receipt_logo.b64").read_text().strip(), validate=True)
    logo = BytesIO(logo_bytes)
    iw, ih = ImageReader(logo).getSize()
    logo.seek(0)
    scale = min(32 * mm / iw, 19 * mm / ih)
    mark = Image(logo, width=iw * scale, height=ih * scale)
    mark.hAlign = "CENTER"
    # drawOn is used directly, so put the logo in a centered table.
    brand = Table([[mark]], colWidths=[inner])
    brand.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
    blocks.append(brand)
    line(receipt["business"], title)
    for key in ("address", "phone"):
        if receipt.get(key):
            line(receipt[key], center)
    if receipt.get("tpin"):
        line("TPIN: " + receipt["tpin"], center)
    line("DIGITAL SALES RECEIPT", center)
    line(receipt["number"], title)
    line(receipt["at"], center)
    line(receipt["order_type"], center)
    if receipt.get("served_by"):
        line("Served by: " + receipt["served_by"])
    line("------------------------------------------------")
    pair("ITEM / QTY", "AMOUNT")
    for item in receipt["lines"]:
        line(item["name"])
        pair(f'{item["quantity"]} x {money(item["each_ngwee"])}', money(item["total_ngwee"]))
        for option in item.get("options", []):
            line(option)
    line("------------------------------------------------")
    pair("Subtotal", money(receipt["subtotal_ngwee"]))
    if receipt.get("discount_ngwee"):
        pair("Discount", money(-receipt["discount_ngwee"]))
    if receipt.get("vat_ngwee"):
        pair("VAT included", money(receipt["vat_ngwee"]))
    pair("TOTAL PAID", money(receipt["total_ngwee"]), True)
    for payment in receipt["payments"]:
        pair(payment["label"], money(payment["amount_ngwee"]))
    if receipt.get("change_ngwee"):
        pair("Change", money(receipt["change_ngwee"]))
    line("Payment status: PAID", center)
    line("------------------------------------------------")
    line(receipt.get("footer") or "Thank you for choosing The Green Buffet.", center)
    line("We look forward to serving you again.", center)
    sizes = [block.wrap(inner, 100000) for block in blocks]
    height = 2 * margin + sum(h + 3 for _, h in sizes)
    out = BytesIO()
    # Use a compact receipt width with automatic pagination for very long sales.
    page_height = min(max(height, 85 * mm), 280 * mm)
    pdf = canvas.Canvas(out, pagesize=(width, page_height), pageCompression=1)
    pdf.setTitle("Green Buffet receipt")
    y = page_height - margin
    for block, (_, h) in zip(blocks, sizes):
        if y - h < margin:
            pdf.showPage()
            y = page_height - margin
        block.drawOn(pdf, margin, y - h)
        y -= h + 3
    pdf.save()
    return out.getvalue()
