<script setup lang="ts">
/**
 * After payment (1.48.0): the receipt QR code appears on its own, and the
 * customer can scan it, ask for an email, or take a printed copy. Nothing
 * here waits for an email to go: it is queued and the cashier moves on.
 * WhatsApp receipts were removed.
 *
 * Every format (the page the QR opens, the PDF, the email, the print) comes
 * from the same saved sale on the server.
 */
import { ref, watch, onMounted, onBeforeUnmount, computed } from 'vue'
import QRCode from 'qrcode'
import { api, ApiError, type Receipt } from '../services/api'
import { kwacha } from '../services/money'
import { saveThermalReceipt } from '../services/receiptPdf'

const props = defineProps<{ receipt: Receipt; orderId: string; showNext?: boolean }>()
const emit = defineEmits<{ (e: 'print'): void; (e: 'next'): void }>()

const BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'

// ---- QR ----
const link = ref('')
const qrImage = ref('')
const qrState = ref<'loading' | 'ready' | 'unavailable' | 'offline'>('loading')
const qrNote = ref('')
const expanded = ref(false)

async function loadQr() {
  link.value = ''; qrImage.value = ''; qrNote.value = ''
  if (!navigator.onLine) { qrState.value = 'offline'; return }
  qrState.value = 'loading'
  const id = props.orderId
  try {
    const r = await api.post<{ url: string; expires_at: string }>(`/sales/orders/${encodeURIComponent(id)}/receipt/qr`, {})
    if (id !== props.orderId) return
    link.value = r.url
    // Drawn here from the link, with no outside service; high contrast, a
    // wide quiet zone and medium error correction scan well off a screen.
    qrImage.value = await QRCode.toDataURL(r.url, { errorCorrectionLevel: 'M', margin: 4, width: 640,
      color: { dark: '#000000', light: '#ffffff' } })
    qrState.value = 'ready'
  } catch (e) {
    if (e instanceof ApiError && e.status === 0) { qrState.value = 'offline'; return }
    qrState.value = 'unavailable'
    qrNote.value = e instanceof ApiError && e.status !== 500 ? e.message : 'The digital receipt is not available right now.'
  }
}

function pdfUrl(download = true) {
  const token = link.value.split('/receipt/')[1] ?? ''
  return `${BASE}/public/receipt/${encodeURIComponent(token)}/pdf${download ? '?download=1' : ''}`
}

function downloadPdf() {
  // The same receipt the customer sees; offline, the till makes one itself.
  if (link.value) window.open(pdfUrl(true), '_blank', 'noopener')
  else saveThermalReceipt(props.receipt)
}

function preview() {
  if (link.value) window.open(link.value, '_blank', 'noopener')
}

// ---- email ----
const emailOpen = ref(false)
const email = ref('')
const consent = ref(false)
const sending = ref(false)
const message = ref('')
const error = ref('')
const validEmail = computed(() => /^[^\s@<>"',;]+@[^\s@<>"',;]+\.[A-Za-z]{2,}$/.test(email.value.trim()) && email.value.trim().length <= 160)

async function sendEmail(resend = false) {
  error.value = ''; message.value = ''
  if (!validEmail.value) { error.value = 'Please enter a valid email address.'; return }
  if (!consent.value) { error.value = 'Please confirm the customer asked for the receipt.'; return }
  if (sending.value) return
  sending.value = true
  try {
    const r = await api.post<{ message: string; created: boolean }>(
      `/sales/orders/${encodeURIComponent(props.orderId)}/receipt/email`, { email: email.value.trim(), consent: true, resend })
    message.value = r.message
    loadHistory()
  } catch (e) {
    error.value = e instanceof ApiError && e.status && e.status < 500 ? e.message : 'Receipt could not be sent. You can try again.'
  } finally {
    sending.value = false
  }
}

// ---- delivery history ----
interface Delivery { id: string; status: string; recipient: string; requested_at: string; requested_by: string; attempts: number }
const history = ref<Delivery[]>([])
let poll: number | undefined
async function loadHistory() {
  const id = props.orderId
  try {
    const rows = await api.get<Delivery[]>(`/sales/orders/${encodeURIComponent(id)}/receipt/deliveries`)
    if (id !== props.orderId) return
    history.value = rows
    window.clearTimeout(poll)
    // While one is still on its way, look again shortly (stops on its own).
    if (rows.some((r) => ['Queued', 'Processing', 'Retrying'].includes(r.status))) poll = window.setTimeout(loadHistory, 4000)
  } catch { /* history is a convenience; the receipt itself is unaffected */ }
}
function when(value: string) {
  return new Intl.DateTimeFormat('en-ZM', { timeStyle: 'short', timeZone: 'Africa/Lusaka' }).format(new Date(value))
}

function reset() {
  emailOpen.value = false; email.value = ''; consent.value = false; message.value = ''; error.value = ''
  history.value = []; expanded.value = false
  loadQr(); loadHistory()
}
onMounted(reset)
watch(() => props.orderId, reset)
onBeforeUnmount(() => window.clearTimeout(poll))

const methods = computed(() => props.receipt.payments.filter((p) => !p.is_refund).map((p) => p.label).join(' + '))
</script>

<template>
  <div class="receipt-done">
    <div class="summary">
      <p class="ok">Payment successful</p>
      <dl>
        <div><dt>Receipt</dt><dd>{{ receipt.number }}</dd></div>
        <div><dt>Total paid</dt><dd class="big">{{ kwacha(receipt.total_ngwee) }}</dd></div>
        <div><dt>Payment</dt><dd>{{ methods }}</dd></div>
        <div v-if="receipt.change_ngwee"><dt>Change</dt><dd>{{ kwacha(receipt.change_ngwee) }}</dd></div>
        <div><dt>Status</dt><dd>{{ receipt.status === 'paid' ? 'Paid' : receipt.status }}</dd></div>
      </dl>
    </div>

    <div class="qr-box" :class="{ expanded }">
      <template v-if="qrState === 'ready'">
        <img :src="qrImage" alt="Receipt QR code" class="qr" @click="expanded = !expanded" />
        <p class="hint">Scan with your phone camera to view and download your receipt.</p>
      </template>
      <p v-else-if="qrState === 'loading'" class="hint">Preparing the receipt QR code…</p>
      <p v-else-if="qrState === 'offline'" class="hint">Digital receipt will be available when the connection returns.</p>
      <p v-else class="hint">{{ qrNote }} <button type="button" class="btn-quiet btn-small" @click="loadQr">Try again</button></p>
    </div>

    <div class="actions">
      <button type="button" class="btn-quiet" :disabled="qrState !== 'ready'" @click="expanded = !expanded">
        {{ expanded ? 'Smaller QR code' : 'Scan QR code' }}
      </button>
      <button type="button" class="btn-quiet" :disabled="qrState === 'offline'" @click="emailOpen = !emailOpen">Send by email</button>
      <button type="button" class="btn-quiet" @click="emit('print')">Print receipt</button>
      <button type="button" class="btn-quiet" @click="downloadPdf">Download PDF</button>
      <button type="button" class="btn-quiet" :disabled="qrState !== 'ready'" @click="preview">Preview receipt</button>
      <button v-if="showNext" type="button" class="btn-primary" @click="emit('next')">Next order</button>
    </div>

    <form v-if="emailOpen" class="email" @submit.prevent="sendEmail(false)">
      <label>Customer email address
        <input v-model="email" type="email" inputmode="email" autocomplete="off" maxlength="160" placeholder="customer@example.com" />
      </label>
      <label class="consent"><input v-model="consent" type="checkbox" /> The customer asked for this receipt</label>
      <div class="actions">
        <button type="submit" class="btn-primary" :disabled="sending || !consent || !email">{{ sending ? 'Queuing…' : 'Send receipt' }}</button>
        <button v-if="message" type="button" class="btn-quiet" :disabled="sending" @click="sendEmail(true)">Send again</button>
      </div>
      <p class="muted small">It is sent in the background; you can start the next order straight away.</p>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="message" class="notice" role="status">{{ message }}</p>

    <ul v-if="history.length" class="history">
      <li v-for="h in history" :key="h.id">
        <span>{{ h.recipient }}</span>
        <span class="state" :class="h.status.toLowerCase()">{{ h.status }}</span>
        <span class="muted">{{ when(h.requested_at) }}</span>
      </li>
    </ul>

    <div v-if="expanded && qrState === 'ready'" class="overlay" role="dialog" aria-label="Receipt QR code" @click="expanded = false">
      <div class="sheet" @click.stop>
        <img :src="qrImage" alt="Receipt QR code" />
        <p>Scan with your phone camera to view and download your receipt.</p>
        <p class="muted">{{ receipt.number }} · {{ kwacha(receipt.total_ngwee) }}</p>
        <button type="button" class="btn-primary" @click="expanded = false">Done</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.receipt-done { display: grid; gap: 0.9rem; margin: 0.5rem 0 0; }
.summary .ok { font-weight: 700; font-size: 1.15rem; margin: 0 0 0.4rem; color: var(--accent, #2f7d32); }
.summary dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: 0.4rem 1rem; margin: 0; }
.summary dt { font-size: 0.78rem; opacity: 0.75; }
.summary dd { margin: 0; font-weight: 600; }
.summary .big { font-size: 1.25rem; }
.qr-box { display: grid; justify-items: center; gap: 0.4rem; }
.qr { width: 11rem; height: 11rem; background: #fff; padding: 0.35rem; border-radius: 0.5rem; cursor: zoom-in; image-rendering: pixelated; }
.hint { margin: 0; text-align: center; font-size: 0.9rem; }
.actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.email { display: grid; gap: 0.6rem; }
.email label { display: grid; gap: 0.3rem; }
.email .consent { display: flex; align-items: center; gap: 0.5rem; }
.small { font-size: 0.82rem; }
.history { list-style: none; padding: 0; margin: 0; display: grid; gap: 0.3rem; font-size: 0.88rem; }
.history li { display: flex; gap: 0.8rem; flex-wrap: wrap; }
.state { font-weight: 600; }
.state.failed, .state.bounced { color: var(--danger, #c0392b); }
.state.sent, .state.delivered { color: var(--accent, #2f7d32); }
.overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.72); display: grid; place-items: center; z-index: 60; padding: 1rem; }
.sheet { background: #fff; color: #111; border-radius: 1rem; padding: 1.2rem; display: grid; justify-items: center; gap: 0.6rem; max-width: 30rem; width: 100%; text-align: center; }
.sheet img { width: min(80vw, 24rem); height: auto; image-rendering: pixelated; }
.sheet .muted { color: #555; }
</style>
