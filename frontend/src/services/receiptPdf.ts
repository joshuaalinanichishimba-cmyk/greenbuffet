import type { Receipt } from './api'
import { kwacha } from './money'

/** Generate a real thermal-size PDF, independent of browser print headers. */
export function thermalReceiptPdf(r: Receipt): File {
  let narrow = false
  try { narrow = JSON.parse(localStorage.getItem('gb-thermal') || '{}').columns === 32 } catch { /* default 80 mm */ }
  const width = (narrow ? 58 : 80) * 72 / 25.4
  const margin = 9
  const cols = narrow ? 29 : 42
  const rows: { text: string; bold: boolean; center: boolean }[] = []
  const clean = (s: string) => s.replace(/[^\x20-\x7e]/g, ' ')
  const line = (s = '', bold = false, center = false) => {
    const t = clean(s)
    for (let i = 0; i < Math.max(1, t.length); i += cols) rows.push({ text: t.slice(i, i + cols), bold, center })
  }
  const pair = (a: string, b: string, bold = false) => {
    if (a.length + b.length >= cols) { line(a, bold); line(b.padStart(cols), bold) }
    else line(a + ' '.repeat(cols - a.length - b.length) + b, bold)
  }
  const rule = () => line('-'.repeat(cols))
  line(r.business, true, true)
  line('DIGITAL SALES RECEIPT', true, true)
  if (r.address) line(r.address, false, true)
  if (r.phone) line('Tel: ' + r.phone, false, true)
  if (r.tpin) line('TPIN: ' + r.tpin, false, true)
  rule()
  line('SALES RECEIPT', true, true)
  line('Order / receipt: ' + r.number)
  line(r.at)
  line(r.order_type)
  line('Status: ' + r.status.toUpperCase())
  if (r.served_by) line('Served by: ' + r.served_by)
  rule()
  pair('ITEM', 'AMOUNT', true)
  for (const item of r.lines) {
    line(item.name, true)
    pair(item.quantity + ' x ' + kwacha(item.each_ngwee), kwacha(item.total_ngwee))
    for (const option of item.options) line('  ' + option)
  }
  rule()
  pair('Subtotal', kwacha(r.subtotal_ngwee))
  if (r.discount_ngwee) pair('Discount', '-' + kwacha(r.discount_ngwee))
  pair('TOTAL', kwacha(r.total_ngwee), true)
  for (const p of r.payments) pair(p.label + (p.is_refund ? ' refund' : ''), kwacha(p.amount_ngwee))
  if (r.change_ngwee) pair('Change', kwacha(r.change_ngwee))
  if (r.vat_ngwee) {
    rule()
    pair('Excluding VAT', kwacha(r.total_ngwee - r.vat_ngwee))
    pair('VAT included', kwacha(r.vat_ngwee))
    pair('Including VAT', kwacha(r.total_ngwee))
  }
  rule()
  line(r.footer || 'Thank you for dining with Green Buffet.', false, true)
  line('We look forward to serving you again.', false, true)
  const font = Math.min(8, (width - 2 * margin) / (cols * .6))
  const step = font + 3
  const height = rows.length * step + 2 * margin + 5
  const escape = (s: string) => s.replace(/([\\()])/g, '\\$1')
  const stream = rows.map((row, i) => {
    const x = row.center ? Math.max(margin, (width - row.text.length * font * .6) / 2) : margin
    return 'BT /' + (row.bold ? 'F2' : 'F1') + ' ' + font.toFixed(2) + ' Tf ' + x.toFixed(2) + ' ' + (height - margin - font - i * step).toFixed(2) + ' Td (' + escape(row.text) + ') Tj ET\n'
  }).join('')
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>', '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ' + width.toFixed(2) + ' ' + height.toFixed(2) + '] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>', '<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>', '<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold >>', '<< /Length ' + stream.length + ' >>\nstream\n' + stream + 'endstream']
  let pdf = '%PDF-1.4\n'
  const offsets = [0]
  objects.forEach((obj, i) => { offsets.push(pdf.length); pdf += (i + 1) + ' 0 obj\n' + obj + '\nendobj\n' })
  const start = pdf.length
  pdf += 'xref\n0 7\n0000000000 65535 f \n' + offsets.slice(1).map(n => String(n).padStart(10, '0') + ' 00000 n \n').join('') + 'trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n' + start + '\n%%EOF\n'
  return new File([pdf], 'GreenBuffet-Receipt-' + r.number.replace(/[^a-zA-Z0-9_-]/g, '-') + '.pdf', { type: 'application/pdf' })
}

export function saveThermalReceipt(r: Receipt): void {
  const file = thermalReceiptPdf(r)
  const url = URL.createObjectURL(file)
  const a = document.createElement('a')
  a.href = url
  a.download = file.name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 60000)
}
