/**
 * Printing straight to a receipt printer, without the browser's print window.
 *
 * Simple version: on a computer with Chrome or Edge, a thermal receipt printer
 * plugged in by USB as a serial (COM) port can be connected once on This
 * device. After that, receipts and kitchen tickets go straight to it, with the
 * paper cut at the end. If it is not connected, unplugged, or the browser
 * cannot do this (phones, Safari, Firefox), the normal print window is used,
 * so printing never simply fails.
 *
 * Technical version: Web Serial (navigator.serial) and ESC/POS, the command
 * language nearly all thermal receipt printers understand. Text is sent as
 * plain ASCII in 42 columns for 80 mm paper (32 for 58 mm), bold on for
 * headings, and GS V to cut. Printers that only appear as USB printers with a
 * Windows driver (not as a COM port) are not reachable this way: for those,
 * the print window with the printer's own driver stays the way. Network
 * printers (port 9100) cannot be reached from a browser at all.
 *
 * Tested only against the ESC/POS byte layout, not on a physical printer.
 */
import { ref } from 'vue'
import type { Receipt } from './api'
import type { OfflineSale } from './offline'

type SerialPortLike = {
  open: (o: { baudRate: number }) => Promise<void>
  close: () => Promise<void>
  writable: WritableStream<Uint8Array> | null
  getInfo?: () => { usbVendorId?: number; usbProductId?: number }
}
type SerialLike = {
  requestPort: () => Promise<SerialPortLike>
  getPorts: () => Promise<SerialPortLike[]>
}

const serial = (): SerialLike | null => (navigator as Navigator & { serial?: SerialLike }).serial ?? null
const SETTINGS_KEY = 'gb-thermal'

export const thermalSupported = typeof navigator !== 'undefined' && !!serial()
export const thermalReady = ref(false)
export const thermalNote = ref('')

interface Settings { baud: number; columns: 32 | 42 }

function settings(): Settings {
  try {
    const s = JSON.parse(localStorage.getItem(SETTINGS_KEY) || 'null')
    if (s && s.baud) return s
  } catch {
    /* storage blocked: defaults */
  }
  return { baud: 19200, columns: 42 }
}

let port: SerialPortLike | null = null

/** On This device: pick the printer's port (the browser asks the person). */
export async function connectThermal(baud: number, columns: 32 | 42): Promise<void> {
  const s = serial()
  if (!s) throw new Error('This browser cannot reach a receipt printer directly. The print window is used instead.')
  port = await s.requestPort()
  await port.open({ baudRate: baud })
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify({ baud, columns }))
  } catch {
    /* only the defaults next time */
  }
  thermalReady.value = true
}

/** At start-up: reconnects the printer chosen before, without asking. */
export async function reconnectThermal(): Promise<void> {
  const s = serial()
  if (!s) return
  try {
    const [known] = await s.getPorts()
    if (!known) return
    await known.open({ baudRate: settings().baud })
    port = known
    thermalReady.value = true
  } catch {
    thermalReady.value = false
  }
}

export async function forgetThermal(): Promise<void> {
  try {
    await port?.close()
  } catch {
    /* already gone */
  }
  port = null
  thermalReady.value = false
  try {
    localStorage.removeItem(SETTINGS_KEY)
  } catch {
    /* nothing kept */
  }
}

// ---- ESC/POS ----------------------------------------------------------------------

const ESC = 0x1b
const GS = 0x1d
const INIT = [ESC, 0x40]
const BOLD_ON = [ESC, 0x45, 1]
const BOLD_OFF = [ESC, 0x45, 0]
const CENTRE = [ESC, 0x61, 1]
const LEFT = [ESC, 0x61, 0]
const DOUBLE = [GS, 0x21, 0x11]
const NORMAL = [GS, 0x21, 0x00]
const CUT = [GS, 0x56, 0x42, 0x03] // feed three lines and cut

const ascii = (text: string) => text
  .replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/[–—]/g, '-')
  .replace(/×/g, 'x').replace(/[^\x20-\x7e\n]/g, '?')
const money = (ngwee: number) => `K${(ngwee / 100).toFixed(2)}`

class Doc {
  bytes: number[] = [...INIT]
  constructor(public cols: number) {}
  raw(codes: number[]) {
    this.bytes.push(...codes)
    return this
  }
  line(text = '') {
    for (const ch of ascii(text)) this.bytes.push(ch.charCodeAt(0))
    this.bytes.push(0x0a)
    return this
  }
  wrap(text: string) {
    const indent = (/^ */.exec(text) ?? [''])[0]
    const words = ascii(text).trim().split(/\s+/)
    let row = ''
    for (const w of words) {
      if ((indent + row + ' ' + w).trimEnd().length > this.cols && row) {
        this.line(indent + row)
        row = w
      } else row = row ? `${row} ${w}` : w
    }
    if (row) this.line(indent + row)
    return this
  }
  pair(left: string, right: string) {
    const room = this.cols - right.length - 1
    const l = ascii(left).slice(0, Math.max(room, 1))
    return this.line(l + ' '.repeat(Math.max(this.cols - l.length - right.length, 1)) + right)
  }
  rule() {
    return this.line('-'.repeat(this.cols))
  }
}

export function receiptBytes(r: Receipt): Uint8Array {
  const d = new Doc(settings().columns)
  d.raw(CENTRE).raw(BOLD_ON).raw(DOUBLE).line(r.business).raw(NORMAL).raw(BOLD_OFF)
  d.raw(BOLD_ON).wrap('ORDER # ' + r.number).raw(BOLD_OFF)
  if (r.address) d.wrap(r.address)
  if (r.phone) d.line(r.phone)
  if (r.tpin) d.line(`TPIN ${r.tpin}`)
  d.raw(LEFT).rule()
  d.line(`Receipt ${r.number}`).line(r.at)
  d.line(r.order_type + (r.customer ? ` - ${r.customer}` : '')).rule()
  for (const l of r.lines) {
    d.pair(`${l.quantity} x ${l.name}`, money(l.total_ngwee))
    if (l.options.length) d.wrap(`  ${l.options.join(', ')}`)
    if (l.note) d.wrap(`  Note: ${l.note}`)
  }
  d.rule()
  if (r.discount_ngwee) d.pair('Discount', `-${money(r.discount_ngwee)}`)
  d.raw(BOLD_ON).pair('TOTAL', money(r.total_ngwee)).raw(BOLD_OFF)
  for (const p of r.payments) d.pair(p.label + (p.is_refund ? ' refund' : ''), money(p.amount_ngwee))
  if (r.change_ngwee) d.pair('Change', money(r.change_ngwee))
  if (r.vat_ngwee) d.pair('Includes VAT', money(r.vat_ngwee))
  d.rule()
  d.raw(CENTRE).raw(BOLD_ON).line(r.status === 'paid' ? 'PAID' : r.status.toUpperCase()).raw(BOLD_OFF)
  if (r.footer) d.wrap(r.footer)
  d.wrap(r.thank_you || 'Thank you for choosing Green Buffet. We look forward to serving you again!')
  d.raw(BOLD_ON).wrap('ORDER # ' + r.number).raw(BOLD_OFF).raw(LEFT)
  d.line().raw(CUT)
  return new Uint8Array(d.bytes)
}

export function ticketBytes(sale: OfflineSale, reprint: boolean): Uint8Array {
  const d = new Doc(settings().columns)
  d.raw(CENTRE).raw(BOLD_ON).line(reprint ? 'KITCHEN TICKET (REPRINT)' : 'KITCHEN TICKET')
    .raw(DOUBLE).line(sale.receipt_number).raw(NORMAL).raw(BOLD_OFF).raw(LEFT)
  d.line(new Date(sale.taken_at).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }))
  d.line(sale.order_type.replace('_', ' ') + (sale.customer_name ? ` - ${sale.customer_name}` : ''))
  d.line(`Cashier ${sale.user_name}`).rule()
  for (const l of sale.lines) {
    d.raw(BOLD_ON).raw(DOUBLE).wrap(`${l.quantity} x ${l.name}`).raw(NORMAL).raw(BOLD_OFF)
    if (l.option_names.length) d.wrap(`  ${l.option_names.join(', ')}`)
    if (l.note) d.wrap(`  NOTE: ${l.note}`)
  }
  d.rule().wrap('Taken offline. Not on the kitchen screen until the till reconnects.').line().raw(CUT)
  return new Uint8Array(d.bytes)
}

/** Sends to the connected printer. False when it is not connected or the
 * send failed, so the caller falls back to the print window. */
export async function printDirect(bytes: Uint8Array): Promise<boolean> {
  if (!port?.writable) return false
  try {
    const writer = port.writable.getWriter()
    await writer.write(bytes)
    writer.releaseLock()
    thermalNote.value = ''
    return true
  } catch {
    thermalReady.value = false
    thermalNote.value = 'The receipt printer stopped answering. Check it is on and plugged in, then connect it again on This device.'
    return false
  }
}
