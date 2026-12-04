<script setup lang="ts">
/** Shared thermal receipt for the till (including offline cash) and order reprints. */
import { computed, ref } from 'vue'
import type { Receipt } from '../services/api'
import { kwacha } from '../services/money'
import logo from '../assets/logo-mark.png'

const props = withDefaults(defineProps<{ receipt: Receipt; preview?: boolean }>(), { preview: false })
const emit = defineEmits<{ close: [] }>()
const key = 'gb.receipt.paper-width'
function savedWidth(): 58 | 80 {
  try { return localStorage.getItem(key) === '58' ? 58 : 80 } catch { return 80 }
}
const width = ref<58 | 80>(savedWidth())
function changeWidth(event: Event) {
  width.value = (event.target as HTMLSelectElement).value === '58' ? 58 : 80
  try { localStorage.setItem(key, String(width.value)) } catch { /* storage optional */ }
}
const exclusive = computed(() => Math.max(0, props.receipt.total_ngwee - props.receipt.vat_ngwee))
const offline = computed(() => props.receipt.number.toLowerCase().includes('(offline)'))
function tendered(p: Receipt['payments'][number]) {
  return p.amount_ngwee + (!p.is_refund && p.label.toLowerCase().includes('cash') ? Math.max(0, props.receipt.change_ngwee) : 0)
}
function print() { window.print() }
defineExpose({ print })
</script>

<template>
  <Teleport to="body">
    <div class="thermal-root" :class="{ open: preview }" @click.self="emit('close')">
      <section class="thermal-stage" role="dialog" aria-label="Sales receipt" :aria-modal="preview ? 'true' : undefined">
        <div v-if="preview" class="thermal-actions">
          <strong>Receipt preview</strong>
          <label>Paper
            <select :value="width" aria-label="Thermal paper width" @change="changeWidth">
              <option :value="80">80 mm</option>
              <option :value="58">58 mm</option>
            </select>
          </label>
          <button type="button" @click="print">Print / PDF</button>
          <button type="button" @click="emit('close')">Close</button>
        </div>
        <p v-if="preview && !receipt.tpin" class="thermal-warning">
          TPIN is missing. An owner must enter the registered TPIN in Business settings.
        </p>
        <article class="thermal-paper" :data-paper="width">
          <header class="thermal-center">
            <img :src="logo" alt="" class="thermal-logo" />
            <h2>{{ receipt.business }}</h2>
            <p class="thermal-order-number">ORDER # {{ receipt.number }}</p>
            <p v-if="receipt.address">{{ receipt.address }}</p>
            <p v-if="receipt.phone">Tel: {{ receipt.phone }}</p>
            <p v-if="receipt.tpin">TPIN: {{ receipt.tpin }}</p>
            <p v-if="receipt.vat_number">VAT No: {{ receipt.vat_number }}</p>
          </header>
          <div class="thermal-divider"></div>
          <h3 class="thermal-title">SALES RECEIPT</h3>
          <div class="thermal-info">
            <div><span>Receipt reference:</span><b>{{ receipt.number }}</b></div>
            <div><span>Date:</span><b>{{ receipt.at }}</b></div>
            <div><span>Order:</span><b>{{ receipt.order_type }}</b></div>
            <div v-if="receipt.customer"><span>Customer:</span><b>{{ receipt.customer }}</b></div>
            <div v-if="receipt.served_by"><span>Cashier:</span><b>{{ receipt.served_by }}</b></div>
            <div v-if="receipt.status !== 'paid'"><span>Status:</span><b>{{ receipt.status.toUpperCase() }}</b></div>
          </div>
          <div class="thermal-divider"></div>
          <div class="thermal-row thermal-small"><b>QTY / ITEM</b><b>AMOUNT</b></div>
          <div v-for="(line, i) in receipt.lines" :key="i" class="thermal-line">
            <div class="thermal-row"><strong>{{ line.quantity }} × {{ line.name }}</strong><b>{{ kwacha(line.total_ngwee) }}</b></div>
            <p v-for="(option, j) in line.options" :key="j" class="thermal-option">+ {{ option }}</p>
            <p v-if="line.note" class="thermal-option">Note: {{ line.note }}</p>
          </div>
          <div class="thermal-divider"></div>
          <div class="thermal-row"><span>Subtotal</span><span>{{ kwacha(receipt.subtotal_ngwee) }}</span></div>
          <div v-if="receipt.discount_ngwee" class="thermal-row"><span>Discount</span><span>−{{ kwacha(receipt.discount_ngwee) }}</span></div>
          <div class="thermal-row thermal-total"><strong>TOTAL</strong><strong>{{ kwacha(receipt.total_ngwee) }}</strong></div>
          <div class="thermal-divider"></div>
          <div v-for="(payment, i) in receipt.payments" :key="i">
            <div class="thermal-row"><span>{{ payment.is_refund ? 'Refund — ' + payment.label : payment.label }}</span><span>{{ kwacha(tendered(payment)) }}</span></div>
            <p v-if="payment.reference" class="thermal-option">Ref: {{ payment.reference }}</p>
          </div>
          <div v-if="receipt.change_ngwee" class="thermal-row"><strong>CHANGE</strong><strong>{{ kwacha(receipt.change_ngwee) }}</strong></div>
          <div v-if="receipt.vat_ngwee > 0">
            <div class="thermal-divider"></div>
            <div class="thermal-row"><span>Excluding VAT</span><span>{{ kwacha(exclusive) }}</span></div>
            <div class="thermal-row"><span>VAT included</span><span>{{ kwacha(receipt.vat_ngwee) }}</span></div>
            <div class="thermal-row"><span>Including VAT</span><span>{{ kwacha(receipt.total_ngwee) }}</span></div>
          </div>
          <div class="thermal-divider"></div>
          <footer class="thermal-center">
            <p v-if="offline"><b>OFFLINE CASH RECEIPT — SYNC PENDING</b></p>
            <p>{{ receipt.footer || 'Thank you for dining with Green Buffet.' }}</p>
            <p>Thank you for visiting Green Buffet.<br />Please come again!</p>
            <p class="thermal-order-repeat">ORDER # {{ receipt.number }}</p>
          </footer>
        </article>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.thermal-root { display:none; }
.thermal-root.open { display:flex; position:fixed; inset:0; z-index:3000; background:#051e0bb8; padding:1rem; align-items:flex-start; justify-content:center; overflow:auto; }
.thermal-stage { max-width:100%; margin:1rem auto; padding:1rem; background:#f5f5f5; border-radius:12px; box-shadow:0 10px 30px #0004; }
.thermal-actions { display:flex; gap:.6rem; flex-wrap:wrap; align-items:center; margin-bottom:.8rem; color:#18201a; }
.thermal-actions strong { flex:1; }
.thermal-actions select,.thermal-actions button { background:white; border:1px solid #888; border-radius:6px; padding:.5rem; color:#18201a; cursor:pointer; }
.thermal-actions button:first-of-type { background:#136b2c; border-color:#136b2c; color:white; }
.thermal-warning { max-width:72mm; padding:7px; margin:0 auto .7rem; background:#fff5dc; color:#6c4500; font:12px system-ui,sans-serif; }
.thermal-paper { width:72mm; max-width:100%; padding:2mm; margin:auto; background:white; color:#000; overflow-wrap:anywhere; font:10px/1.35 "Courier New",Courier,monospace; box-shadow:0 1px 5px #0002; }
.thermal-paper[data-paper="58"] { width:48mm; font-size:9px; }
.thermal-paper * { color:#000!important; background:transparent!important; box-sizing:border-box; }
.thermal-center { text-align:center; }
.thermal-center p { margin:3px 0; }
.thermal-logo { display:block; width:20mm; max-height:16mm; object-fit:contain; filter:grayscale(1) contrast(1.6); margin:0 auto 2mm; }
.thermal-center h2 { font:bold 14px/1.2 "Courier New",monospace; margin:3px 0; }
.thermal-order-number { font:bold 18px/1.2 "Courier New",monospace; margin:8px 0!important; overflow-wrap:anywhere; }
.thermal-order-repeat { font-weight:bold; margin-top:8px!important; }
.thermal-paper[data-paper="58"] .thermal-order-number { font-size:14px; }
.thermal-title { font:bold 12px/1.2 "Courier New",monospace; text-align:center; margin:5px 0; }
.thermal-divider { border-top:1px dashed black; margin:7px 0; }
.thermal-info > div,.thermal-row { display:flex; gap:5px; justify-content:space-between; align-items:baseline; margin:3px 0; }
.thermal-info b,.thermal-row > :last-child { text-align:right; overflow-wrap:anywhere; }
.thermal-row > :last-child { flex:0 0 auto; font-variant-numeric:tabular-nums; }
.thermal-row > :first-child { min-width:0; }
.thermal-small { font-size:.93em; }
.thermal-line { margin:6px 0; break-inside:avoid; }
.thermal-option { padding-left:1em; margin:2px 0; font-size:.93em; }
.thermal-total { margin-top:7px; font-size:1.3em; }
@page { margin:0; }
@media print {
  :global(body > #app) { display:none!important; }
  :global(html),:global(body) { padding:0!important; margin:0!important; background:white!important; }
  .thermal-root { display:block!important; position:static!important; padding:0!important; margin:0!important; background:white!important; overflow:visible!important; }
  .thermal-stage { padding:0!important; margin:0!important; box-shadow:none!important; border-radius:0!important; background:white!important; }
  .thermal-actions,.thermal-warning { display:none!important; }
  .thermal-paper { max-width:none!important; margin:0!important; box-shadow:none!important; }
}
</style>
