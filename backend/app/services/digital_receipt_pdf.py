"""Customer-facing receipt PDF. All financial values come from the saved sale."""
from io import BytesIO
from base64 import b64decode
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.utils import ImageReader
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle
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
    head = ParagraphStyle("head", parent=center, fontName="Helvetica-Bold", fontSize=10, leading=14)
    small = ParagraphStyle("small", parent=normal, fontSize=8, leading=10)
    small_b = ParagraphStyle("small_b", parent=small, fontName="Helvetica-Bold")
    small_c = ParagraphStyle("small_c", parent=small, alignment=1)
    small_bc = ParagraphStyle("small_bc", parent=small_b, alignment=1)
    small_r = ParagraphStyle("small_r", parent=small, alignment=2)
    small_br = ParagraphStyle("small_br", parent=small_b, alignment=2)
    center_small = ParagraphStyle("center_small", parent=small, alignment=1)
    blocks = []

    def rule():
        r = Table([[""]], colWidths=[inner], rowHeights=[1.5 * mm])
        r.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999"))]))
        blocks.append(r)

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

    show_logo = receipt.get("show_logo", True)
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
    if show_logo:
        blocks.append(brand)
    line(receipt["business"], title)
    for key in ("address", "phone", "email"):
        if receipt.get(key):
            line(receipt[key], center)
    if receipt.get("tpin"):
        line("TPIN: " + receipt["tpin"], center)
    if receipt.get("vat_number"):
        line("VAT No: " + receipt["vat_number"], center)
    blocks.append(Spacer(1, 2 * mm))
    line("SALES RECEIPT", head)
    pair("Receipt No", receipt["number"])
    when = str(receipt.get("at") or "")
    date, _, time = when.partition(",")
    pair("Date", date.strip())
    if time.strip():
        pair("Time", time.strip())
    rule()
    cols = [inner * .46, inner * .1, inner * .2, inner * .24]
    rows = [[p("Item", small_b), p("Qty", small_bc), p("Price", small_br), p("Amount", small_br)]]
    for item in receipt["lines"]:
        name = escape(str(item["name"]))
        for option in item.get("options", []):
            name += f'<br/><font size="7" color="#555555">{escape(str(option))}</font>'
        rows.append([Paragraph(name, small), p(item["quantity"], small_c), p(money(item["each_ngwee"]), small_r),
                     p(money(item["total_ngwee"]), small_r)])
    items = Table(rows, colWidths=cols, repeatRows=1)
    items.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 1), ("TOPPADDING", (0, 0), (-1, -1), 2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                               ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#999999"))]))
    blocks.append(items)
    rule()
    pair("Subtotal", money(receipt["subtotal_ngwee"]))
    if receipt.get("discount_ngwee"):
        pair("Discount", money(-receipt["discount_ngwee"]))
    if receipt.get("vat_ngwee"):
        pair("VAT included", money(receipt["vat_ngwee"]))
    pair("TOTAL PAID", money(receipt["total_ngwee"]), True)
    rule()
    methods = " + ".join(pm["label"] for pm in receipt["payments"] if not pm.get("is_refund"))
    pair("Payment method", methods or "-")
    if receipt.get("received_ngwee"):
        pair("Amount received", money(receipt["received_ngwee"]))
    if receipt.get("change_ngwee"):
        pair("Change", money(receipt["change_ngwee"]))
    status = str(receipt.get("status") or "Paid")
    line(status.upper(), head)
    if receipt.get("refunded_ngwee"):
        line(f"Refunded: {money(receipt['refunded_ngwee'])}", center)
    if receipt.get("qr_url"):
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing
        widget = QrCodeWidget(receipt["qr_url"], barLevel="M")
        x1, y1, x2, y2 = widget.getBounds()
        side = 30 * mm
        drawing = Drawing(side, side, transform=[side / (x2 - x1), 0, 0, side / (y2 - y1), 0, 0])
        drawing.add(widget)
        qr = Table([[drawing]], colWidths=[inner])
        qr.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
        blocks.append(qr)
        line("Scan to view your digital receipt.", center_small)
    rule()
    if receipt.get("footer"):
        line(receipt["footer"], center_small)
    thanks = receipt.get("thank_you") or "Thank you for choosing Green Buffet. We look forward to serving you again!"
    line(thanks, center)
    sizes = [block.wrap(inner, 100000) for block in blocks]
    height = 2 * margin + sum(h + 3 for _, h in sizes)
    out = BytesIO()
    # Use a compact receipt width with automatic pagination for very long sales.
    page_height = min(max(height, 85 * mm), 280 * mm)
    pdf = canvas.Canvas(out, pagesize=(width, page_height), pageCompression=1)
    pdf.setTitle(f"Green Buffet receipt {receipt.get('number', '')}")
    pdf.setAuthor(str(receipt.get("business") or "Green Buffet"))
    y = page_height - margin
    for block, (_, h) in zip(blocks, sizes):
        if y - h < margin:
            pdf.showPage()
            y = page_height - margin
        block.drawOn(pdf, margin, y - h)
        y -= h + 3
    pdf.save()
    return out.getvalue()
