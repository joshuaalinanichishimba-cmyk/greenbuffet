<script setup lang="ts">
import { ref, watch } from 'vue'
import type { Receipt } from '../services/api'
import { kwacha } from '../services/money'
import { thermalReceiptPdf, saveThermalReceipt } from '../services/receiptPdf'
const props = defineProps<{ receipt: Receipt }>()
const phone = ref('')
const consent = ref(false)
const error = ref('')
const notice = ref('')
const busy = ref(false)
watch(() => props.receipt.number, () => { phone.value = ''; consent.value = false; error.value = ''; notice.value = '' })
function internationalPhone(raw: string): string | null {
  let n = raw.trim().replace(/[\s()-]/g, '')
  if (/^0[0-9]{9}$/.test(n)) n = '+260' + n.slice(1)
  else if (/^[0-9]{9}$/.test(n)) n = '+260' + n
  else if (/^260[0-9]{9}$/.test(n)) n = '+' + n
  else if (n.startsWith('00')) n = '+' + n.slice(2)
  return /^\+[1-9][0-9]{7,14}$/.test(n) ? n : null
}
function openWhatsApp() {
  error.value = ''; notice.value = ''
  const n = internationalPhone(phone.value)
  if (!n) { error.value = 'Enter a valid phone number, including country code for international customers.'; return }
  if (!consent.value) { error.value = 'Confirm the customer requested this receipt.'; return }
  if (props.receipt.status !== 'paid') return
  const text = [props.receipt.business, 'Thank you for choosing The Green Buffet.', 'Order / receipt: ' + props.receipt.number, 'Amount: ' + kwacha(props.receipt.total_ngwee), 'Payment status: Paid', 'We look forward to serving you again.'].join('\n')
  const url = 'https://wa.me/' + n.slice(1) + '?text=' + encodeURIComponent(text)
  window.open(url, '_blank', 'noopener,noreferrer')
  notice.value = 'WhatsApp opened with a payment summary. Confirm the recipient and press Send there. To send the full receipt, attach the downloaded PDF manually.'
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
    <label>Customer WhatsApp number <input v-model="phone" type="tel" autocomplete="off" placeholder="+260 97 000 0000" /></label>
    <label class="consent"><input v-model="consent" type="checkbox" /> Customer requested this receipt</label>
    <div class="actions">
      <button type="button" class="btn-primary" :disabled="!consent || busy" @click="openWhatsApp">Open WhatsApp</button>
      <button type="button" class="btn-quiet" :disabled="!consent || busy" @click="sharePdf">Share PDF</button>
      <button type="button" class="btn-quiet" @click="saveThermalReceipt(receipt)">Download PDF</button>
    </div>
    <small>Use the restaurant's authorised WhatsApp account. Sharing requires internet; the POS cannot verify delivery.</small>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
  </div>
</template>
<style scoped>
.digital-actions { display:grid; gap:.75rem; margin:1rem 0; }
.digital-actions label { display:grid; gap:.35rem; }
.digital-actions .consent { display:flex; align-items:center; }
.actions { display:flex; flex-wrap:wrap; gap:.5rem; }
.paper { background:white; color:#171717; padding:1rem; margin:.75rem 0; border:1px solid #ccc; max-width:26rem; overflow-wrap:anywhere; }
.paper small { display:block; }
.item { display:flex; justify-content:space-between; gap:.75rem; margin:.5rem 0; }
.item span:last-child { white-space:nowrap; }
.total { border-top:1px solid #777; padding-top:.6rem; }
</style>
