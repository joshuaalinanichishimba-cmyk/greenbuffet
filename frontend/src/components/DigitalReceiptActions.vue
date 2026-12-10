<script setup lang="ts">
import { ref, watch, onMounted } from 'vue'
import logo from '../assets/logo-full.png'
import { api, type Receipt } from '../services/api'
import { kwacha } from '../services/money'
import { thermalReceiptPdf, saveThermalReceipt } from '../services/receiptPdf'
const props = defineProps<{ receipt: Receipt; orderId: string }>()
const phone = ref('')
const email = ref('')
const channel = ref<'whatsapp' | 'email'>('whatsapp')
const whatsappEnabled = ref(false)
const emailEnabled = ref(false)
const settingsReady = ref(false)
const settingsError = ref('')
async function loadDeliverySettings() {
  settingsReady.value = false; settingsError.value = ''
  try {
    const s = await api.settings()
    whatsappEnabled.value = s.values['receipt.whatsapp_enabled'] === 'true'
    emailEnabled.value = s.values['receipt.email_enabled'] === 'true'
    if (!whatsappEnabled.value && emailEnabled.value) channel.value = 'email'
    if (!emailEnabled.value && whatsappEnabled.value) channel.value = 'whatsapp'
    settingsReady.value = true
  } catch { settingsError.value = 'Could not load receipt delivery settings.' }
}
onMounted(loadDeliverySettings)
const emailAccepted = ref(false)
watch(email, () => { emailAccepted.value = false })
const consent = ref(false)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const historyBusy = ref(false)
const historyError = ref('')
const history = ref<{ id: string; channel: string; state: string; created_at: string; created_by: string; expires_at: string; revoked: boolean; recipient: string | null }[]>([])
async function loadHistory() {
  historyBusy.value = true; historyError.value = ''
  const id = props.orderId
  try {
    const rows = await api.get<typeof history.value>(`/sales/orders/${encodeURIComponent(id)}/receipt/shares`)
    if (id === props.orderId) history.value = rows
  } catch (e) { historyError.value = e instanceof Error ? e.message : 'Could not load receipt history.' }
  finally { historyBusy.value = false }
}
function stateLabel(state: string) {
  return ({ prepared: 'Link prepared — sending not verified', accepted: 'Accepted by email provider', processing: 'Processing', unknown: 'Acceptance unconfirmed', delivered: 'Delivered', failed: 'Failed', bounced: 'Bounced' } as Record<string, string>)[state] || state
}
function displayDate(value: string) {
  return new Intl.DateTimeFormat('en-ZM', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Africa/Lusaka' }).format(new Date(value))
}
watch(() => props.orderId, () => { history.value = []; historyError.value = '' })
watch(() => props.receipt.number, () => { phone.value = ''; email.value = ''; emailAccepted.value = false; consent.value = false; error.value = ''; notice.value = '' })
function internationalPhone(raw: string): string | null {
  let n = raw.trim().replace(/[\s()-]/g, '')
  if (/^0[0-9]{9}$/.test(n)) n = '+260' + n.slice(1)
  else if (/^[0-9]{9}$/.test(n)) n = '+260' + n
  else if (/^260[0-9]{9}$/.test(n)) n = '+' + n
  else if (n.startsWith('00')) n = '+' + n.slice(2)
  return /^\+[1-9][0-9]{7,14}$/.test(n) ? n : null
}
const whatsappUrl = ref('')
watch([phone, consent, () => props.orderId], () => { whatsappUrl.value = '' })
async function prepareWhatsApp() {
  error.value = ''; notice.value = ''; whatsappUrl.value = ''
  const n = internationalPhone(phone.value)
  if (!n) { error.value = 'Enter a valid phone number, including country code for international customers.'; return }
  if (!settingsReady.value || !whatsappEnabled.value || !consent.value || props.receipt.status !== 'paid' || busy.value) return
  busy.value = true
  try {
    const result = await api.post<{ url: string; expires_at: string }>(`/sales/orders/${encodeURIComponent(props.orderId)}/receipt/share`, { consent: true })
    const link = new URL(result.url)
    if (link.protocol !== 'https:' || link.hostname !== 'pos.thegreenbuffet.com') throw new Error('Receipt link is not on the official domain.')
    const text = [props.receipt.business, 'Thank you for choosing The Green Buffet.', 'Order / receipt: ' + props.receipt.number, 'Amount: ' + kwacha(props.receipt.total_ngwee), 'Payment status: Paid', 'View or save your receipt: ' + link.href, 'Link expires: ' + displayDate(result.expires_at) + ' (Zambia time).'].join('\n')
    whatsappUrl.value = 'https://wa.me/' + n.slice(1) + '?text=' + encodeURIComponent(text)
    notice.value = 'Receipt link prepared. Open WhatsApp, confirm the recipient and press Send. Delivery is not verified.'
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Could not prepare the receipt.'
  } finally { busy.value = false }
}
async function sendEmail() {
  error.value = ''; notice.value = ''
  const recipient = email.value.trim()
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(recipient) || recipient.length > 160) {
    error.value = 'Enter a valid customer email address.'; return
  }
  if (!settingsReady.value || !emailEnabled.value || !consent.value || props.receipt.status !== 'paid' || busy.value || emailAccepted.value) return
  busy.value = true
  try {
    const result = await api.post<{ delivery: string }>(`/sales/orders/${encodeURIComponent(props.orderId)}/receipt/share`, { consent: true, email: recipient })
    if (result.delivery === 'accepted') {
      emailAccepted.value = true
      notice.value = 'Email accepted by the provider. The PDF receipt is attached; final delivery is not yet confirmed.'
    } else { notice.value = 'Email status: ' + result.delivery }
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Could not send the receipt. Check the delivery history before retrying.'
  } finally { busy.value = false }
}
async function sharePdf() {
  error.value = ''; notice.value = ''
  if (!consent.value || props.receipt.status !== 'paid' || busy.value) return
  busy.value = true
  try {
    const file = thermalReceiptPdf(props.receipt)
    if (navigator.canShare?.({ files: [file] }) && navigator.share) {
      await navigator.share({ files: [file], title: 'Green Buffet receipt' })
      notice.value = 'Device sharing completed. Delivery is not verified.'
    } else {
      saveThermalReceipt(props.receipt)
      notice.value = 'PDF downloaded. Attach it manually in WhatsApp or email.'
    }
  } catch (e) {
    if (!(e instanceof DOMException && e.name === 'AbortError')) error.value = 'Sharing could not be completed. Download the PDF instead.'
  } finally { busy.value = false }
}
</script>
<template>
  <div v-if="receipt.status === 'paid'" class="digital-actions">
    <details>
      <summary>Preview digital receipt</summary>
      <div class="paper">
        <img :src="logo" alt="The Green Buffet" class="receipt-logo" />
        <strong>{{ receipt.business }}</strong>
        <div>SALES RECEIPT · {{ receipt.number }}</div>
        <small>{{ receipt.address }} {{ receipt.phone }}</small>
        <small>{{ receipt.at }} · {{ receipt.order_type }}</small>
        <small>Served by {{ receipt.served_by }}</small>
        <div v-for="(item, i) in receipt.lines" :key="i" class="item">
          <div>{{ item.quantity }} × {{ item.name }}<small v-for="(option, j) in item.options" :key="j">{{ option }}</small></div>
          <span>{{ kwacha(item.total_ngwee) }}</span>
        </div>
        <div class="item"><span>Subtotal</span><span>{{ kwacha(receipt.subtotal_ngwee) }}</span></div>
        <div v-if="receipt.discount_ngwee" class="item"><span>Discount</span><span>{{ kwacha(receipt.discount_ngwee) }}</span></div>
        <div v-if="receipt.vat_ngwee" class="item"><span>VAT included</span><span>{{ kwacha(receipt.vat_ngwee) }}</span></div>
        <div class="item total"><b>Total · Paid</b><b>{{ kwacha(receipt.total_ngwee) }}</b></div>
        <small>{{ receipt.footer }}</small>
      </div>
    </details>
    <p v-if="settingsError" role="alert">{{ settingsError }} <button type="button" class="btn-quiet" @click="loadDeliverySettings">Retry</button></p>
    <p v-else-if="!settingsReady">Loading delivery options…</p>
    <p v-else-if="!whatsappEnabled && !emailEnabled">Digital delivery is disabled by the owners.</p>
    <template v-if="settingsReady && (whatsappEnabled || emailEnabled)">
    <label>Delivery method
      <select v-model="channel" :disabled="busy">
        <option v-if="whatsappEnabled" value="whatsapp">WhatsApp</option>
        <option v-if="emailEnabled" value="email">Email</option>
      </select>
    </label>
    <label v-if="channel === 'whatsapp'">Customer WhatsApp number <input v-model="phone" :disabled="busy" type="tel" autocomplete="off" placeholder="+260 97 000 0000" /></label>
    <label v-else>Customer email address <input v-model="email" :disabled="busy" type="email" autocomplete="off" maxlength="160" placeholder="customer@example.com" /></label>
    <label class="consent"><input v-model="consent" type="checkbox" /> Customer requested this receipt</label>
    <div class="actions">
      <button v-if="channel === 'whatsapp'" type="button" class="btn-primary" :disabled="!consent || busy" @click="prepareWhatsApp">{{ busy ? 'Preparing…' : 'Prepare WhatsApp receipt' }}</button>
      <button v-if="channel === 'email'" type="button" class="btn-primary" :disabled="!consent || busy || emailAccepted" @click="sendEmail">{{ busy ? 'Sending…' : emailAccepted ? 'Email accepted' : 'Send receipt by email' }}</button>
      <a v-if="channel === 'whatsapp' && whatsappUrl" :href="whatsappUrl" target="_blank" rel="noopener noreferrer" class="btn-primary">Open WhatsApp &amp; send</a>
      <button type="button" class="btn-quiet" :disabled="!consent || busy" @click="sharePdf">Share PDF</button>
      <button type="button" class="btn-quiet" @click="saveThermalReceipt(receipt)">Download PDF</button>
    </div>
    <small v-if="channel === 'whatsapp'">Use the restaurant's authorised WhatsApp account. Sharing requires internet; the POS cannot verify delivery.</small>
    <small v-else>Confirm the address before sending. The email includes the PDF and a secure receipt link.</small>
    </template>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <details>
      <summary>Receipt delivery history</summary>
      <button type="button" class="btn-quiet" :disabled="historyBusy" @click="loadHistory">{{ historyBusy ? 'Loading…' : 'Load / refresh history' }}</button>
      <p v-if="historyError" role="alert">{{ historyError }}</p>
      <p v-if="!history.length && !historyBusy">No delivery attempts loaded.</p>
      <div v-for="row in history" :key="row.id" class="history-row">
        <b>{{ row.channel === 'email' ? 'Email' : 'WhatsApp' }} · {{ stateLabel(row.state) }}</b>
        <small>{{ displayDate(row.created_at) }} · {{ row.created_by }}</small>
        <small v-if="row.recipient">{{ row.recipient }}</small>
        <small>{{ row.revoked ? 'Link revoked' : 'Link expires ' + displayDate(row.expires_at) }}</small>
      </div>
    </details>
  </div>
</template>
<style scoped>
.digital-actions { display:grid; gap:.75rem; margin:1rem 0; }
.digital-actions label { display:grid; gap:.35rem; }
.digital-actions .consent { display:flex; align-items:center; }
.actions { display:flex; flex-wrap:wrap; gap:.5rem; }
.paper { background:white; color:#171717; padding:1rem; margin:.75rem 0; border:1px solid #ccc; max-width:26rem; overflow-wrap:anywhere; }
.paper small { display:block; }
.receipt-logo { display:block; max-width:160px; max-height:70px; object-fit:contain; margin:0 auto .75rem; }
.item { display:flex; justify-content:space-between; gap:.75rem; margin:.5rem 0; }
.item span:last-child { white-space:nowrap; }
.history-row { display:grid; gap:.25rem; padding:.65rem 0; border-bottom:1px solid var(--line, #aaa); }
.total { border-top:1px solid #777; padding-top:.6rem; }
</style>
