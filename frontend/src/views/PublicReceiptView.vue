<script setup lang="ts">
/**
 * The customer's receipt (1.48.0), opened from the QR code on the till or
 * the link in the receipt email. No sign-in, no staff menus, always a white
 * page whatever theme the staff app uses. Everything shown comes from the
 * restaurant's saved sale; nothing in the address can change an amount.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import QRCode from 'qrcode'
import logo from '../assets/logo-full.png'

interface Line { name: string; quantity: number; each_ngwee: number; total_ngwee: number; options: string[] }
interface View {
  business: string; address: string; phone: string; email: string; tpin: string; vat_number: string
  number: string; at: string; order_type: string; lines: Line[]
  subtotal_ngwee: number; discount_ngwee: number; vat_ngwee: number; total_ngwee: number
  payments: { label: string; amount_ngwee: number }[]; received_ngwee: number | null; change_ngwee: number
  status: string; refunded_ngwee: number; footer: string; thank_you: string; show_logo: boolean; show_qr: boolean
  pdf_url: string; link: string
}

const BASE = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
const route = useRoute()
const token = String(route.params.token ?? '')
const view = ref<View | null>(null)
const problem = ref('')
const loading = ref(true)
const qr = ref('')
const shared = ref('')

function k(ngwee: number | null | undefined) {
  const n = Math.round(Number(ngwee || 0))
  const sign = n < 0 ? '-' : ''
  const abs = Math.abs(n)
  return `${sign}K${Math.floor(abs / 100).toLocaleString('en-ZM')}.${String(abs % 100).padStart(2, '0')}`
}
const date = computed(() => (view.value?.at ?? '').split(',')[0]?.trim() ?? '')
const time = computed(() => (view.value?.at ?? '').split(',')[1]?.trim() ?? '')
const methods = computed(() => view.value?.payments.map((p) => p.label).join(' + ') ?? '')

async function load() {
  loading.value = true
  problem.value = ''
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
    problem.value = 'This receipt link is not valid. Ask the restaurant for a new one.'
    loading.value = false
    return
  }
  try {
    const r = await fetch(`${BASE}/public/receipt/${encodeURIComponent(token)}`, { cache: 'no-store', credentials: 'omit' })
    if (r.status === 429) problem.value = 'Too many requests. Please wait a few minutes and try again.'
    else if (!r.ok) problem.value = 'This receipt link is not valid or has expired. Ask the restaurant for a new one.'
    else {
      view.value = (await r.json()) as View
      document.title = `Receipt ${view.value.number} · ${view.value.business}`
      if (view.value.show_qr) {
        qr.value = await QRCode.toDataURL(window.location.href.split('#')[0], { errorCorrectionLevel: 'M', margin: 2, width: 320 })
      }
    }
  } catch {
    problem.value = 'The receipt could not be loaded. Check your connection and try again.'
  } finally {
    loading.value = false
  }
}

function download() {
  window.location.href = `${BASE}/public/receipt/${encodeURIComponent(token)}/pdf?download=1`
}

function printPage() {
  window.print()
}

async function share() {
  shared.value = ''
  const url = window.location.href.split('#')[0]
  try {
    if (navigator.share) await navigator.share({ title: `Receipt ${view.value?.number ?? ''}`, url })
    else {
      await navigator.clipboard.writeText(url)
      shared.value = 'Link copied.'
    }
  } catch { /* the customer closed the share sheet */ }
}

let before = { bg: '', scheme: '' }
onMounted(() => {
  before = { bg: document.body.style.background, scheme: document.documentElement.style.colorScheme }
  document.body.style.background = '#f3f4f1'
  document.documentElement.style.colorScheme = 'light'
  const robots = document.createElement('meta')
  robots.name = 'robots'
  robots.content = 'noindex, nofollow, noarchive'
  robots.id = 'gb-receipt-robots'
  document.head.appendChild(robots)
  load()
})
onBeforeUnmount(() => {
  document.body.style.background = before.bg
  document.documentElement.style.colorScheme = before.scheme
  document.getElementById('gb-receipt-robots')?.remove()
})
</script>

<template>
  <main class="page">
    <p v-if="loading" class="state">Loading your receipt…</p>
    <section v-else-if="problem" class="card state">
      <img :src="logo" alt="Green Buffet" class="logo" />
      <p>{{ problem }}</p>
    </section>
    <template v-else-if="view">
      <article class="card receipt">
        <header>
          <img v-if="view.show_logo" :src="logo" alt="Green Buffet" class="logo" />
          <h1>{{ view.business }}</h1>
          <p v-if="view.address">{{ view.address }}</p>
          <p v-if="view.phone">{{ view.phone }}</p>
          <p v-if="view.email">{{ view.email }}</p>
          <p v-if="view.tpin">TPIN: {{ view.tpin }}</p>
          <p v-if="view.vat_number">VAT No: {{ view.vat_number }}</p>
        </header>
        <h2>Sales receipt</h2>
        <dl class="meta">
          <div><dt>Receipt No</dt><dd>{{ view.number }}</dd></div>
          <div><dt>Date</dt><dd>{{ date }}</dd></div>
          <div v-if="time"><dt>Time</dt><dd>{{ time }}</dd></div>
        </dl>
        <table class="items">
          <thead><tr><th>Item</th><th class="c">Qty</th><th class="r">Price</th><th class="r">Amount</th></tr></thead>
          <tbody>
            <tr v-for="(l, i) in view.lines" :key="i">
              <td>{{ l.name }}<small v-for="(o, j) in l.options" :key="j">{{ o }}</small></td>
              <td class="c">{{ l.quantity }}</td>
              <td class="r">{{ k(l.each_ngwee) }}</td>
              <td class="r">{{ k(l.total_ngwee) }}</td>
            </tr>
          </tbody>
        </table>
        <dl class="sums">
          <div><dt>Subtotal</dt><dd>{{ k(view.subtotal_ngwee) }}</dd></div>
          <div v-if="view.discount_ngwee"><dt>Discount</dt><dd>-{{ k(view.discount_ngwee) }}</dd></div>
          <div v-if="view.vat_ngwee"><dt>VAT included</dt><dd>{{ k(view.vat_ngwee) }}</dd></div>
          <div class="total"><dt>Total paid</dt><dd>{{ k(view.total_ngwee) }}</dd></div>
        </dl>
        <dl class="sums pay">
          <div><dt>Payment method</dt><dd>{{ methods }}</dd></div>
          <div v-if="view.received_ngwee"><dt>Amount received</dt><dd>{{ k(view.received_ngwee) }}</dd></div>
          <div v-if="view.change_ngwee"><dt>Change</dt><dd>{{ k(view.change_ngwee) }}</dd></div>
        </dl>
        <p class="paid-state" :class="{ refunded: view.status !== 'Paid' }">{{ view.status }}</p>
        <p v-if="view.refunded_ngwee" class="note">Refunded: {{ k(view.refunded_ngwee) }}. The original sale is shown above.</p>
        <img v-if="qr" :src="qr" alt="QR code for this receipt" class="qr" />
        <footer>
          <p v-if="view.footer">{{ view.footer }}</p>
          <p>{{ view.thank_you }}</p>
        </footer>
      </article>
      <nav class="buttons">
        <button type="button" class="primary" @click="download">Download PDF</button>
        <button type="button" @click="printPage">Print receipt</button>
        <button type="button" @click="share">Share receipt</button>
      </nav>
      <p v-if="shared" class="note center">{{ shared }}</p>
    </template>
  </main>
</template>

<style scoped>
.page { min-height: 100vh; background: #f3f4f1; color: #1d2620; padding: 1.2rem 0.8rem 2.5rem; font-family: Arial, Helvetica, sans-serif;
  display: grid; justify-items: center; align-content: start; gap: 1rem; color-scheme: light; }
.card { background: #fff; color: #1d2620; width: 100%; max-width: 26rem; border-radius: 0.9rem; border: 1px solid #e2e2dc;
  padding: 1.4rem 1.2rem; box-shadow: 0 2px 10px rgba(0, 0, 0, 0.05); }
.state { text-align: center; }
.logo { display: block; margin: 0 auto 0.4rem; max-width: 9rem; max-height: 4.5rem; object-fit: contain; }
header { text-align: center; }
header h1 { font-size: 1.35rem; margin: 0.2rem 0 0.3rem; color: #14532d; font-family: Arial, Helvetica, sans-serif; }
header p { margin: 0.1rem 0; font-size: 0.88rem; color: #3d4a42; }
h2 { text-align: center; font-size: 0.95rem; letter-spacing: 0.08em; text-transform: uppercase; margin: 1.1rem 0 0.6rem;
  color: #1d2620; font-family: Arial, Helvetica, sans-serif; }
dl { margin: 0; }
dl div { display: flex; justify-content: space-between; gap: 1rem; padding: 0.18rem 0; }
dt { color: #4b5a51; }
dd { margin: 0; font-weight: 600; text-align: right; }
.items { width: 100%; border-collapse: collapse; margin: 0.8rem 0; font-size: 0.9rem; }
.items th { font-size: 0.78rem; text-transform: uppercase; color: #4b5a51; border-bottom: 1px solid #cfd3cc; padding: 0.35rem 0;
  text-align: left; background: transparent; font-weight: 700; letter-spacing: 0; }
.items td { color: #1d2620; background: transparent; }
.items td { padding: 0.4rem 0; vertical-align: top; border-bottom: 1px solid #f0f0ec; }
.items td small { display: block; color: #66736b; font-size: 0.78rem; }
.c { text-align: center !important; width: 2.5rem; }
.r { text-align: right !important; white-space: nowrap; padding-left: 0.5rem !important; }
.sums { border-top: 1px solid #cfd3cc; padding-top: 0.4rem; margin-top: 0.3rem; }
.sums.pay { margin-top: 0.6rem; }
.total dt, .total dd { font-size: 1.15rem; font-weight: 700; color: #14532d; }
.paid-state { text-align: center; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; color: #14532d; margin: 0.9rem 0 0.3rem; }
.paid-state.refunded { color: #9a3412; }
.note { font-size: 0.85rem; color: #4b5a51; text-align: center; margin: 0.2rem 0; }
.center { text-align: center; }
.qr { display: block; width: 8rem; height: 8rem; margin: 0.8rem auto 0; image-rendering: pixelated; }
footer { border-top: 1px solid #cfd3cc; margin-top: 0.8rem; padding-top: 0.6rem; text-align: center; font-size: 0.9rem; }
footer p { margin: 0.2rem 0; }
.buttons { display: flex; flex-wrap: wrap; justify-content: center; gap: 0.5rem; width: 100%; max-width: 26rem; }
.buttons button { flex: 1 1 8rem; padding: 0.8rem 1rem; border-radius: 0.6rem; border: 1px solid #14532d; background: #fff; color: #14532d;
  font-weight: 700; font-size: 0.95rem; cursor: pointer; }
.buttons .primary { background: #14532d; color: #fff; }
@media print {
  .page { background: #fff; padding: 0; }
  .card { border: 0; box-shadow: none; max-width: 80mm; padding: 0; }
  .buttons, .note.center { display: none; }
}
</style>
