<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import AppShell from '../components/AppShell.vue'
import {
  ApiError, api, serverNotAnswering,
  type MenuCategory, type MenuOptionItem, type MenuProduct, type Order, type ProductOption,
  type CardTerminal, type LencoCollection, type Receipt, type Shift,
} from '../services/api'
import { fileUrl } from '../services/files'
import { kwacha, toNgwee } from '../services/money'
import { session } from '../stores/session'
import ManagerApproval from '../components/ManagerApproval.vue'
import {
  keepMenu, keepReady, keepReceiptHeader, keptMenu, keptReady, keptReceiptHeader, reachable, sent,
  setAside, syncNow, takeOfflineSale, tryAgain, waiting, countPrint, keepOfflineShift, keptOfflineShift,
  type OfflineSale, type OfflineShift,
} from '../services/offline'
import { busy as saleOpenForUpdates } from '../services/appUpdate'
import { clockOffline, myPass, offlineClocks } from '../services/offlineDevice'
import { saveThermalReceipt } from '../services/receiptPdf'
import DigitalReceiptActions from '../components/DigitalReceiptActions.vue'
import OfflineReadiness from '../components/OfflineReadiness.vue'
import { printDirect, receiptBytes, ticketBytes, thermalNote } from '../services/thermal'

type CartLine = {
  product: MenuProduct
  quantity: number
  // price is what the pick costs on this line: its own price, plus the
  // group's extra charge when it is beyond the included number.
  options: { group: string; item: MenuOptionItem; price: number }[]
  note: string
}

const shift = ref<Shift | null>(null)
const categories = ref<MenuCategory[]>([])
const products = ref<MenuProduct[]>([])
const cart = ref<CartLine[]>([])
// On a phone the order sits under the menu, so a bar at the bottom keeps the
// count and total in sight and jumps to the order with one tap.
const cartBox = ref<HTMLElement | null>(null)
const itemCount = computed(() => cart.value.reduce((n, l) => n + l.quantity, 0))
function showOrder() {
  cartBox.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
// Hidden while the order itself is on screen, so it never covers its buttons.
const cartInView = ref(false)
let cartWatch: IntersectionObserver | undefined
watch(cartBox, (el) => {
  cartWatch?.disconnect()
  if (!el || typeof IntersectionObserver === 'undefined') return
  cartWatch = new IntersectionObserver(([e]) => { cartInView.value = e.isIntersecting }, { threshold: 0.15 })
  cartWatch.observe(el)
})
onUnmounted(() => cartWatch?.disconnect())
const loading = ref(true)
const error = ref('')
const busy = ref(false)

const selectedCategory = ref('')
const search = ref('')
// One photograph per dish, so the tiles are recognisable at a glance.
const photos = ref<Record<string, string>>({})

// Choosing options for an item before it goes in the basket.
const building = ref<{ product: MenuProduct; chosen: Map<string, MenuOptionItem[]> } | null>(null)

const openFloat = ref('200')
const closing = reactive({ open: false, counted: '', note: '', saving: false, needsNote: false })
// Changing cashier without emptying the drawer: the person leaving counts,
// the person arriving types their own sign-in here, and the drawer moves
// across with that count as the new float.
const handover = reactive({ open: false, counted: '', note: '', email: '', password: '', saving: false, needsNote: false, doneTo: '' })

const customer = reactive({ name: '', phone: '', order_type: 'takeaway', discount: '', discountReason: '' })

const placed = ref<Order | null>(null)
const payment = reactive({ method: 'cash', amount: '', tendered: '', reference: '', confirmed: false })

// ---- a manager's approval on the spot -------------------------------------
// When the server says something needs a manager, the approval box opens and
// the same request is sent again with the manager's details.
const approval = reactive<{ what: string; error: string; retry: ((a: { email: string; password: string }) => Promise<void>) | null }>({
  what: '', error: '', retry: null,
})
function needsManager(e: unknown) {
  return e instanceof ApiError && /approv/i.test(e.message) && e.status === 403
}
async function approveWith(a: { email: string; password: string }) {
  if (!approval.retry) return
  approval.error = ''
  try {
    await approval.retry(a)
    approval.retry = null
  } catch (e) {
    approval.error = e instanceof ApiError ? e.message : 'Not approved.'
  }
}

// ---- cash moved in or out of the drawer -----------------------------------
const cashMove = reactive({ open: false, kind: 'drop', amount: '', reason: '', saving: false, done: '' })
async function moveCash() {
  const amount = toNgwee(cashMove.amount || '')
  if (amount === null || amount <= 0 || cashMove.reason.trim().length < 3) {
    error.value = 'Enter the amount and what it was for.'
    return
  }
  cashMove.saving = true
  error.value = ''
  try {
    await api.post('/sales/cash', { kind: cashMove.kind, amount_ngwee: amount, reason: cashMove.reason.trim() })
    cashMove.done = `${kwacha(amount)} recorded. A manager confirms it.`
    cashMove.amount = ''
    cashMove.reason = ''
    cashMove.open = false
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not record that.'
  } finally {
    cashMove.saving = false
  }
}

// ---- orders taken but not yet paid ----------------------------------------
const held = ref<Order[]>([])
async function loadHeld() {
  try {
    const open = await api.get<Order[]>('/sales/orders?status=open')
    held.value = open.filter((o) => o.created_by === shift.value?.opened_by)
  } catch {
    held.value = []
  }
}
function recall(o: Order) {
  placed.value = o
  payment.amount = (o.outstanding_ngwee / 100).toFixed(2)
  payment.tendered = ''
  payment.reference = ''
  payment.confirmed = false
}
// Put an unpaid order back into the basket to change it; placing it again
// changes the same order rather than making a new one.
const changing = ref<Order | null>(null)
function change(o: Order) {
  const lines: CartLine[] = []
  for (const l of o.lines) {
    const product = products.value.find((p) => p.id === l.product_id)
    if (!product) {
      error.value = `${l.product_name} is no longer on the menu, so this order cannot be changed. Cancel it instead.`
      return
    }
    const options = l.options.map((opt) => {
      for (const g of product.option_groups) {
        const item = g.items.find((i) => i.id === opt.option_item_id)
        if (item) return { group: g.name, item, price: opt.price_ngwee }
      }
      return null
    }).filter((x): x is { group: string; item: MenuOptionItem; price: number } => x !== null)
    lines.push({ product, quantity: l.quantity, options, note: l.note })
  }
  cart.value = lines
  customer.name = o.customer_name
  customer.phone = o.customer_phone
  customer.order_type = o.order_type
  changing.value = o
  placed.value = null
}
const receipt = ref<Receipt | null>(null)

const shown = computed(() => {
  const term = search.value.trim().toLowerCase()
  return products.value.filter((p) => {
    if (!p.is_active) return false
    if (selectedCategory.value && p.category_id !== selectedCategory.value) return false
    if (!term) return true
    return p.name.toLowerCase().includes(term) || p.code.toLowerCase().includes(term)
  })
})

const subtotal = computed(() =>
  cart.value.reduce(
    (total, line) =>
      total +
      (line.product.price_ngwee + line.options.reduce((s, o) => s + o.price, 0)) *
        line.quantity,
    0,
  ),
)
const discountNgwee = computed(() => Math.min(toNgwee(customer.discount || '0') ?? 0, subtotal.value))

// Loyalty at the counter, as the demo has it: a stamp card. A phone number
// finds the customer and shows their card. A full card makes the cheapest
// bowl or burrito free, and the server takes it off when the order is made;
// nobody has to remember to press anything.
const known = ref<{ id: string; name: string; stamps: number; stamps_needed: number; free_ready: boolean } | null>(null)

// Only look again when the number has changed. Leaving the box is also what
// happens when the cashier clicks "Go to payment", and clearing the card here
// would move that button between mouse-down and mouse-up and lose the click.
let lookedUp = ''
async function lookUpCustomer() {
  const digits = customer.phone.replace(/\D/g, '')
  if (digits === lookedUp) return
  lookedUp = digits
  known.value = null
  if (digits.length < 9) return
  try {
    known.value = await api.get(`/customers/by-phone/${encodeURIComponent(customer.phone.trim())}`)
  } catch {
    // Not a customer yet. They become one when this order is paid for.
  }
}

// A promotion code. The till asks the server what it is worth so the
// cashier can tell the customer before taking money; the server works it
// out again when the order is made, which is the figure that counts.
const promo = reactive({ code: '', off: 0, message: '' })
let checkedCode = ''
let checkedFood = -1
async function checkPromo() {
  const code = promo.code.trim()
  const foodNow = Math.max(0, subtotal.value - discountNgwee.value)
  // The same rule as the phone box: nothing changed, nothing to redraw.
  if (code.toUpperCase() === checkedCode && foodNow === checkedFood) return
  checkedCode = code.toUpperCase()
  checkedFood = foodNow
  promo.off = 0
  promo.message = ''
  if (!code) return
  try {
    const food = Math.max(0, subtotal.value - discountNgwee.value)
    const result = await api.get<{ code: string; discount_ngwee: number }>(
      `/dashboard/promotions/check/${encodeURIComponent(code)}?food_ngwee=${food}`,
    )
    promo.off = result.discount_ngwee
    promo.message = `${result.code}: ${kwacha(result.discount_ngwee)} off`
  } catch (e) {
    promo.message = e instanceof ApiError ? e.message : 'That code could not be checked.'
  }
}

const total = computed(() => Math.max(0, subtotal.value - discountNgwee.value - promo.off))

// A code checked against one basket says nothing about a bigger one: check
// it again whenever the food total moves. The server works it out once more
// when the order is made, so this only keeps the screen truthful.
watch(subtotal, () => {
  if (promo.code.trim()) checkPromo()
})

const owing = computed(() => placed.value?.outstanding_ngwee ?? 0)
const changeDue = computed(() => {
  if (payment.method !== 'cash') return 0
  const tendered = toNgwee(payment.tendered || '0') ?? 0
  const amount = toNgwee(payment.amount || '0') ?? 0
  return Math.max(tendered - amount, 0)
})

const methods = [
  { id: 'cash', label: 'Cash' },
  { id: 'airtel', label: 'Airtel Money' },
  { id: 'mtn', label: 'MTN MoMo' },
  { id: 'zamtel', label: 'Zamtel Kwacha' },
  { id: 'card', label: 'Card' },
  { id: 'account', label: 'On account' },
]

// ---- card machines ----
const terminals = ref<CardTerminal[]>([])
const cardMachine = ref('')

// ---- Lenco: the payment request to the customer's phone ----
const lencoOn = ref(false)
const momo = reactive({ phone: '', manual: false, sending: false, key: '', keyFor: '' })
const collection = ref<LencoCollection | null>(null)
const waitedSeconds = ref(0)
let momoTimer: number | undefined
let momoTick: number | undefined
const PREFIX_NETWORK: Record<string, string> = { '97': 'airtel', '77': 'airtel', '96': 'mtn', '76': 'mtn', '95': 'zamtel', '75': 'zamtel' }
const NETWORK_NAME: Record<string, string> = { airtel: 'Airtel Money', mtn: 'MTN MoMo', zamtel: 'Zamtel Kwacha' }
const isMomo = computed(() => ['airtel', 'mtn', 'zamtel'].includes(payment.method))
const usePrompt = computed(() => lencoOn.value && isMomo.value && !momo.manual)
/** The number as digits, and the network its first digits belong to. */
const momoDigits = computed(() => momo.phone.replace(/[\s\-()+]/g, ''))
const momoNetwork = computed(() => {
  const d = momoDigits.value
  const local = d.startsWith('260') ? d.slice(3) : d.startsWith('0') ? d.slice(1) : ''
  return /^\d{9}$/.test(local) ? PREFIX_NETWORK[local.slice(0, 2)] ?? null : null
})
const momoNumberOk = computed(() => /^(0\d{9}|260\d{9})$/.test(momoDigits.value))
watch(momoNetwork, (n) => { if (n && isMomo.value) payment.method = n })
// A different way to pay starts clean: a card's approval code or a message
// about the card machine has nothing to do with Airtel, and the reverse.
watch(() => payment.method, (now, before) => {
  if (now === before) return
  error.value = ''
  payment.confirmed = false
  const momoSwitch = ['airtel', 'mtn', 'zamtel'].includes(now) && ['airtel', 'mtn', 'zamtel'].includes(before)
  if (!momoSwitch) payment.reference = ''
})
const promptWaiting = computed(() => !!collection.value && ['requested', 'pending', 'pay-offline'].includes(collection.value.status))

async function loadPaymentHelpers() {
  try {
    lencoOn.value = (await api.lencoStatus()).enabled
  } catch {
    lencoOn.value = false
  }
  try {
    terminals.value = await api.cardTerminals()
    if (terminals.value.length === 1) cardMachine.value = terminals.value[0].id
  } catch {
    terminals.value = []
  }
}

function stopPolling() {
  window.clearTimeout(momoTimer)
  window.clearInterval(momoTick)
}
onUnmounted(stopPolling)

async function sendPrompt() {
  if (!placed.value) return
  const amount = toNgwee(payment.amount || '')
  if (amount === null || amount <= 0) { error.value = 'Enter the amount being paid.'; return }
  if (amount > owing.value) { error.value = `That is more than the ${kwacha(owing.value)} owed.`; return }
  if (!momoNumberOk.value) { error.value = 'Type the customer\'s number as 0971234567.'; return }
  if (!momoNetwork.value) {
    error.value = 'That is not a mobile money number. Airtel numbers start 097 or 077, MTN 096 or 076, Zamtel 095 or 075.'
    return
  }
  const body = { order_id: placed.value.id, phone: momoDigits.value, operator: momoNetwork.value, amount_ngwee: amount }
  // The same request sent again (no answer, a double tap) keeps its key, so
  // the customer is asked once.
  const fingerprint = JSON.stringify(body)
  if (fingerprint !== momo.keyFor) {
    momo.key = crypto.randomUUID()
    momo.keyFor = fingerprint
  }
  momo.sending = true
  error.value = ''
  try {
    collection.value = await api.lencoCollect(body, momo.key)
    afterCheck()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not send the request.'
  } finally {
    momo.sending = false
  }
}

function startWaiting() {
  stopPolling()
  const started = collection.value ? new Date(collection.value.created_at).getTime() : Date.now()
  momoTick = window.setInterval(() => { waitedSeconds.value = Math.floor((Date.now() - started) / 1000) }, 1000)
  const poll = async () => {
    await checkPrompt(false)
    if (promptWaiting.value) momoTimer = window.setTimeout(poll, waitedSeconds.value > 180 ? 10_000 : 3_000)
  }
  momoTimer = window.setTimeout(poll, 3_000)
}

async function checkPrompt(byHand = true) {
  if (!collection.value) return
  try {
    collection.value = await api.lencoCollection(collection.value.id)
    afterCheck(false)
  } catch (e) {
    if (byHand) error.value = e instanceof ApiError ? e.message : 'Could not check.'
  }
}

async function afterCheck(restart = true) {
  const c = collection.value
  if (!c) return
  if (['requested', 'pending', 'pay-offline'].includes(c.status)) {
    if (restart) startWaiting()
    return
  }
  stopPolling()
  momo.keyFor = ''
  if (c.status === 'successful' && placed.value) {
    const updated = await api.order(placed.value.id)
    placed.value = updated
    collection.value = null
    if (updated.status === 'paid') {
      receipt.value = await api.receipt(updated.id)
      keepReceiptHeader(receipt.value)
      shift.value = await api.currentShift()
    } else {
      payment.amount = (updated.outstanding_ngwee / 100).toFixed(2)
    }
  }
}

async function stopPrompt() {
  if (!collection.value) return
  try {
    collection.value = await api.lencoStop(collection.value.id)
    if (collection.value.status === 'abandoned') {
      stopPolling()
      momo.keyFor = ''
    } else afterCheck(false)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not stop waiting.'
  }
}

function clearPrompt() {
  stopPolling()
  collection.value = null
}

async function load() {
  loading.value = true
  error.value = ''
  // Already known to be offline: open the offline till straight away rather
  // than waiting for the server to fail to answer.
  if ((navigator.onLine === false || reachable.value === false) && (await startOfflineTill())) {
    loading.value = false
    return
  }
  try {
    // A server that does not answer within ten seconds is treated as out of
    // reach, so the till goes on taking cash instead of sitting on Loading.
    // If it answers later, the till reloads by itself once it is reachable.
    let slow: number | undefined
    const tooSlow = new Promise<never>((_, reject) => {
      slow = window.setTimeout(() => {
        serverNotAnswering()
        reject(new ApiError(0, 'The server is not answering.'))
      }, 10_000)
    })
    const [s, c, p] = await Promise.race([
      Promise.all([api.currentShift(), api.menuCategories(), api.menuProducts()]), tooSlow,
    ]).finally(() => window.clearTimeout(slow))
    shift.value = s
    categories.value = c
    products.value = p
    offline.value = false
    loadPhotos().catch(() => undefined)
    // Kept on this device for the moment the network drops.
    keepMenu(c, p)
    api.get<{ shift_id: string | null; user_id: string; user_name: string }>('/sales/offline/ready')
      .then(async (r) => {
        await keepReady(r)
        // The server has the till now (or a real one is open): the offline
        // one is no longer needed on this device.
        if (r.shift_id) await keepOfflineShift(r.user_id, null)
      }).catch(() => undefined)
  } catch (e) {
    if (e instanceof ApiError && e.status === 0 && (await startOfflineTill())) return
    error.value = e instanceof ApiError ? e.message : 'Could not load the till.'
  } finally {
    loading.value = false
  }
}
// ---- selling with the server out of reach ---------------------------------
// The menu and this person's open till come from the last time the till
// loaded. Cash only, at the prices on screen; no discounts, codes or stamp
// cards, because the server decides those. Each sale is saved on this device
// first and sent when the server answers.
const offline = ref(false)
const offlinePay = reactive({ open: false, tendered: '', saving: false })
const note = ref('')
const offlineReceipt = ref<OfflineSale | null>(null)

// A till opened offline: only when the owners allow it, which the person's
// offline pass then says ("open_till"). The float is typed here, and the
// server makes the till session when its first sale arrives.
const offlineShift = ref<OfflineShift | null>(null)
const mayOpenOffline = ref(false)
const offlineFloat = ref('')

async function openTillOffline() {
  const me = session.user.value
  const ngwee = Math.round(Number(offlineFloat.value || '0') * 100)
  if (!me || !Number.isFinite(ngwee) || ngwee < 0) {
    error.value = 'Type the float in kwacha, for example 200.'
    return
  }
  const opened: OfflineShift = { id: crypto.randomUUID().replace(/-/g, ''), opened_at: new Date().toISOString(),
    float_ngwee: ngwee }
  await keepOfflineShift(me.id, opened)
  error.value = ''
  mayOpenOffline.value = false
  await startOfflineTill()
}

async function startOfflineTill(): Promise<boolean> {
  const me = session.user.value
  if (!me) return false
  const [menu, ready, local, pass] = await Promise.all([keptMenu(), keptReady(me.id), keptOfflineShift(me.id),
    myPass(me.id)])
  offlineShift.value = local
  const shiftId = ready?.shift_id ?? local?.id ?? null
  if (!menu || !shiftId) {
    mayOpenOffline.value = !!menu && !!pass && pass.state === 'ready' && pass.scope.includes('open_till')
    error.value = !menu
      ? 'No connection to the server, and this device has not loaded the menu before. Cash sales offline need the till to have opened once with the network up.'
      : mayOpenOffline.value
        ? 'No connection to the server, and your till is not open. The owners allow opening it offline: count the float below.'
        : 'No connection to the server, and your till was not open when it was last reached. Open the till once the connection is back.'
    return false
  }
  offline.value = true
  categories.value = menu.categories
  products.value = menu.products
  shift.value = {
    id: shiftId, opened_by: me.name, opened_at: '', float_ngwee: 0, closed_at: null, closed_by: null,
    expected_ngwee: null, counted_ngwee: null, variance_ngwee: null, note: '', is_open: true, orders: 0,
    sales_ngwee: 0, cash_ngwee: null, by_method: [],
  }
  menuKeptAt.value = menu.at
  portionsAtLoad.value = ready?.portions_left ?? {}
  stockAsOf.value = ready?.stock_as_of ?? ''
  return true
}
const menuKeptAt = ref('')

// Stock while offline: how many the stock on record could make when the till
// last loaded, less what this device has sold offline since. Other tills'
// sales are not known here, so it is a guide, said so on screen, and a low or
// zero figure warns but never stops a sale the customer has already chosen.
const portionsAtLoad = ref<Record<string, number>>({})
const stockAsOf = ref('')
const LOW_PORTIONS = 5
const portionsLeft = computed(() => {
  const left: Record<string, number> = { ...portionsAtLoad.value }
  const since = stockAsOf.value ? Date.parse(stockAsOf.value) : 0
  for (const sale of waiting.value) {
    if (Date.parse(sale.taken_at) < since) continue
    for (const line of sale.lines) if (line.product_id in left) left[line.product_id] -= line.quantity
  }
  return left
})
function stockNote(productId: string): string {
  if (!offline.value || !(productId in portionsLeft.value)) return ''
  const n = portionsLeft.value[productId]
  if (n <= 0) return 'None left on record'
  return n <= LOW_PORTIONS ? `About ${n} left` : ''
}

// When the server answers again, the till goes back to normal by itself,
// unless a sale is half way through.
watch(reachable, async (ok) => {
  if (ok && offline.value && !offlinePay.open && !offlineReceipt.value && !cart.value.length) await load()
})

const myProblems = computed(() => waiting.value.filter((s) => s.state === 'problem' && (s.user_id === session.user.value?.id || session.can('cash.approve'))))
const myWaiting = computed(() => waiting.value.filter((s) => s.state === 'waiting' && s.user_id === session.user.value?.id))
const recentlySent = computed(() => sent.value.filter((s) => s.notes.length).slice(0, 5))

function goOfflinePay() {
  if (!cart.value.length) return
  // Discounts, promotion codes and stamp cards are decided by the server, so
  // offline they are left off and the sale goes through at menu prices,
  // rather than holding up the customer. The cashier is told what was left off.
  const left: string[] = []
  if (discountNgwee.value) left.push('the discount')
  if (promo.code.trim()) left.push('the promotion code')
  if (customer.phone.trim()) left.push('the stamp card')
  customer.discount = ''
  promo.code = ''
  customer.phone = ''
  error.value = ''
  note.value = left.length
    ? `Offline: sold at menu prices. ${left.join(', ').replace(/, ([^,]*)$/, ' and $1')} ${left.length === 1 ? 'needs' : 'need'} the connection, so ${left.length === 1 ? 'it was' : 'they were'} left off this sale.`
    : ''
  offlinePay.tendered = ''
  offlinePay.open = true
}

const offlineChange = computed(() => {
  const given = toNgwee(offlinePay.tendered || '0') ?? 0
  return Math.max(given - total.value, 0)
})

async function takeOfflineCash() {
  const given = offlinePay.tendered.trim() ? toNgwee(offlinePay.tendered) : null
  if (given !== null && given < total.value) {
    error.value = 'The cash given is less than the total.'
    return
  }
  const me = session.user.value
  if (!me || !shift.value) return
  offlinePay.saving = true
  error.value = ''
  try {
    const saved = await takeOfflineSale({
      user_id: me.id, user_name: me.name, shift_id: shift.value.id,
      offline_shift: offlineShift.value && offlineShift.value.id === shift.value.id
        ? { opened_at: offlineShift.value.opened_at, float_ngwee: offlineShift.value.float_ngwee } : undefined,
      order_type: customer.order_type, customer_name: customer.name.trim(), note: '',
      charged_ngwee: total.value, tendered_ngwee: given,
      lines: cart.value.map((line) => ({
        product_id: line.product.id, quantity: line.quantity, note: line.note.trim(),
        options: line.options.map((o) => ({ option_item_id: o.item.id })),
        name: line.product.name, option_names: line.options.map((o) => o.item.name), total_ngwee: lineTotal(line),
      })),
    })
    offlineReceipt.value = saved
    offlinePay.open = false
    receipt.value = await receiptFromSale(saved, false)
  } catch {
    error.value = 'This device could not save the sale, so it was not taken. Do not hand over the food; try again.'
  } finally {
    offlinePay.saving = false
  }
}

/** The receipt for a sale saved on this device, built from what was saved. */
async function receiptFromSale(sale: OfflineSale, reprint: boolean): Promise<Receipt> {
  const header = await keptReceiptHeader()
  const given = sale.tendered_ngwee
  return {
    business: header?.business || 'The Green Buffet', address: header?.address || '', phone: header?.phone || '',
    tpin: header?.tpin || '', number: `${sale.receipt_number} (offline)${reprint ? ' REPRINT' : ''}`,
    at: new Date(sale.taken_at).toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }),
    served_by: sale.user_name, order_type: sale.order_type.replace('_', ' '), customer: sale.customer_name, status: 'paid',
    lines: sale.lines.map((l) => ({ name: l.name, quantity: l.quantity, each_ngwee: Math.round(l.total_ngwee / l.quantity), total_ngwee: l.total_ngwee, options: l.option_names, note: l.note })),
    subtotal_ngwee: sale.charged_ngwee, discount_ngwee: 0, total_ngwee: sale.charged_ngwee, vat_ngwee: 0,
    payments: [{ label: 'Cash', amount_ngwee: given ?? sale.charged_ngwee, reference: '', is_refund: false }],
    change_ngwee: given !== null ? given - sale.charged_ngwee : 0,
    // Said plainly: this is the device's own record until the system has it.
    footer: 'Offline receipt: taken while the till could not reach the system, and not yet recorded there. '
      + 'Your order number follows when it reconnects. ' + (header?.footer || ''),
  } as Receipt
}

// What the printer is given: the customer's receipt or the kitchen's ticket.
const printMode = ref<'receipt' | 'ticket'>('receipt')
const ticket = ref<{ sale: OfflineSale; reprint: boolean } | null>(null)

async function printOffline(sale: OfflineSale, what: 'receipt' | 'ticket') {
  const before = await countPrint(sale.id, what)
  if (what === 'receipt') {
    receipt.value = await receiptFromSale(sale, before > 0)
    printMode.value = 'receipt'
    // Straight to a connected receipt printer when there is one; the print
    // window otherwise, so printing never simply fails.
    if (await printDirect(receiptBytes(receipt.value))) return
    saveThermalReceipt(receipt.value)
    return
  } else {
    ticket.value = { sale, reprint: before > 0 }
    printMode.value = 'ticket'
    if (await printDirect(ticketBytes(sale, before > 0))) return
  }
  await nextTick()
  window.print()
}

// While a basket or a payment is open, an app update waits.
watch([() => cart.value.length, () => offlinePay.open], ([items, paying]) => {
  saleOpenForUpdates.value = items > 0 || paying
}, { immediate: true })

async function loadPhotos() {
  const stored = await api.storedFiles({ attached_to: 'product', kind: 'photo' })
  const primary = new Map<string, string>()
  for (const photo of stored) {
    if (!photo.attached_id) continue
    if (photo.is_primary || !primary.has(photo.attached_id)) primary.set(photo.attached_id, photo.id)
  }
  for (const [productId, photoId] of primary) {
    try {
      photos.value = { ...photos.value, [productId]: await fileUrl(photoId, true) }
    } catch {
      /* a tile without its picture still sells the dish */
    }
  }
}

// ---- the basket survives a lock or a change of person ----------------------
// On a shared counter computer someone may lock the screen or hand over
// mid-order. Each person's unfinished basket is kept on this computer under
// their own account and comes back when they sign in again. It is only a
// draft: nothing reaches the server until the order is placed, so nothing can
// be charged twice or appear under the wrong name.
const draftKey = () => `gb-till-draft-${session.user.value?.id ?? ''}`
function saveDraft() {
  try {
    if (!cart.value.length) localStorage.removeItem(draftKey())
    else localStorage.setItem(draftKey(), JSON.stringify({ cart: cart.value, customer: { ...customer }, at: Date.now() }))
  } catch {
    /* storage full or blocked: the basket simply is not kept */
  }
}
function restoreDraft() {
  try {
    const raw = localStorage.getItem(draftKey())
    if (!raw || cart.value.length) return
    const draft = JSON.parse(raw) as { cart: CartLine[]; customer: typeof customer; at: number }
    // A basket from another day is stale: prices and stock may have moved on.
    if (Date.now() - draft.at > 12 * 3600_000) {
      localStorage.removeItem(draftKey())
      return
    }
    cart.value = draft.cart
    Object.assign(customer, draft.customer)
  } catch {
    /* unreadable draft: start clean */
  }
}
watch([cart, () => ({ ...customer })], saveDraft, { deep: true })

onMounted(async () => {
  await load()
  await loadHeld()
  restoreDraft()
  loadPaymentHelpers()
})

// Clock in with the till (1.45.0): ticked when the person is not clocked in.
// Closing the till never clocks anyone out: a cashier may still be working.
const clockWithTill = ref(true)
const clockedInAlready = ref(false)
api.get<{ clocked_in: boolean }>('/people/me').then((m) => { clockedInAlready.value = m.clocked_in }).catch(() => { clockedInAlready.value = true })

// Clocking while offline, on an approved till under the person's offline pass.
const offlineClockNote = ref('')
const myOfflineClock = computed(() => [...offlineClocks.value].reverse().find((c) => c.user_id === session.user.value?.id))
async function clockOfflineNow(kind: 'in' | 'out') {
  const me = session.user.value
  if (!me) return
  offlineClockNote.value = ''
  try {
    const c = await clockOffline(me.id, me.name, kind)
    offlineClockNote.value = `Clocked ${kind} at ${new Date(c.at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka' })}, saved on this till. It is sent when the server answers.`
  } catch (e) {
    offlineClockNote.value = e instanceof Error ? e.message : 'Could not clock offline.'
  }
}

async function openTill() {
  const float = toNgwee(openFloat.value || '0')
  if (float === null) {
    error.value = 'Enter the opening float as a number, for example 200.'
    return
  }
  busy.value = true
  error.value = ''
  try {
    shift.value = await api.openShift(float, !clockedInAlready.value && clockWithTill.value)
    if (!clockedInAlready.value && clockWithTill.value) clockedInAlready.value = true
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not open the till.'
  } finally {
    busy.value = false
  }
}

async function closeTill() {
  const counted = toNgwee(closing.counted || '')
  if (counted === null) {
    error.value = 'Count the drawer and enter the total, for example 1250.50.'
    return
  }
  closing.saving = true
  error.value = ''
  try {
    const closed = await api.closeShift(shift.value!.id, counted, closing.note.trim())
    shift.value = closed
    closing.open = false
    closing.counted = ''
    closing.note = ''
    closing.needsNote = false
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not close the till.'
    // Out by more than the limit: the reason box opens and the same count
    // is sent again with it.
    if (e instanceof ApiError && e.status === 409 && /note/.test(e.message)) closing.needsNote = true
  } finally {
    closing.saving = false
  }
}

async function handOver() {
  const counted = toNgwee(handover.counted || '')
  if (counted === null) {
    error.value = 'Count the drawer and enter the total, for example 1250.50.'
    return
  }
  handover.saving = true
  error.value = ''
  try {
    const out = await api.post<{ opened: { opened_by: string }; orders_moved: number }>(`/sales/shifts/${shift.value!.id}/handover`, {
      counted_ngwee: counted, note: handover.note.trim(), incoming: { email: handover.email.trim(), password: handover.password },
    })
    Object.assign(handover, { open: false, counted: '', note: '', email: '', password: '', needsNote: false, doneTo: out.opened.opened_by })
    shift.value = null
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not hand the till over.'
    if (e instanceof ApiError && e.status === 409 && /note/.test(e.message)) handover.needsNote = true
  } finally {
    handover.password = ''
    handover.saving = false
  }
}

async function signOutForNext() {
  await session.signOutEverywhere(true)
  window.location.assign('/login')
}

function choose(product: MenuProduct) {
  error.value = ''
  if (!product.is_available) {
    error.value = `${product.name} is sold out.`
    return
  }
  if (!product.option_groups.length) {
    addToCart(product, [])
    return
  }
  building.value = { product, chosen: new Map(product.option_groups.map((g) => [g.group_id, []])) }
}

function toggleOption(group: ProductOption, item: MenuOptionItem) {
  if (!building.value) return
  const current = building.value.chosen.get(group.group_id) ?? []
  const at = current.findIndex((i) => i.id === item.id)
  let next: MenuOptionItem[]
  if (at !== -1) {
    next = current.filter((i) => i.id !== item.id)
  } else if (group.max_select === 1) {
    next = [item]
  } else if (current.length >= group.max_select) {
    error.value = `At most ${group.max_select} from ${group.name}.`
    return
  } else {
    next = [...current, item]
  }
  error.value = ''
  building.value.chosen = new Map(building.value.chosen).set(group.group_id, next)
}

function isChosen(groupId: string, itemId: string) {
  return (building.value?.chosen.get(groupId) ?? []).some((i) => i.id === itemId)
}

// The picks priced as the server will price them: in a group with an
// "N included" rule, every pick after the first N carries the extra charge.
function pricedPicks(product: MenuProduct, chosen: Map<string, MenuOptionItem[]>) {
  const out: { group: string; item: MenuOptionItem; price: number }[] = []
  for (const group of product.option_groups) {
    ;(chosen.get(group.group_id) ?? []).forEach((item, index) => {
      const extra = group.free_count && index >= group.free_count ? group.extra_ngwee ?? 0 : 0
      out.push({ group: group.name, item, price: item.price_ngwee + extra })
    })
  }
  return out
}

function groupRule(g: ProductOption) {
  const pick = g.min_select === g.max_select ? `pick ${g.max_select}` : `pick ${g.min_select} to ${g.max_select}`
  return g.free_count ? `${pick} · ${g.free_count} included, then +${kwacha(g.extra_ngwee ?? 0)} each` : pick
}

function overIncluded(g: ProductOption) {
  const n = (building.value?.chosen.get(g.group_id) ?? []).length
  return g.free_count ? Math.max(0, n - g.free_count) : 0
}

const buildTotal = computed(() => {
  if (!building.value) return 0
  return pricedPicks(building.value.product, building.value.chosen)
    .reduce((sum, pick) => sum + pick.price, building.value.product.price_ngwee)
})

const buildReady = computed(() => {
  if (!building.value) return false
  return building.value.product.option_groups.every(
    (g) => (building.value!.chosen.get(g.group_id) ?? []).length >= g.min_select,
  )
})

function confirmBuild() {
  if (!building.value || !buildReady.value) return
  addToCart(building.value.product, pricedPicks(building.value.product, building.value.chosen))
  building.value = null
}

function addToCart(product: MenuProduct, options: { group: string; item: MenuOptionItem; price: number }[]) {
  const key = (line: CartLine) =>
    line.product.id + line.options.map((o) => o.item.id).sort().join(',') + line.note
  const candidate: CartLine = { product, quantity: 1, options, note: '' }
  const existing = cart.value.find((line) => key(line) === key(candidate))
  if (existing) existing.quantity += 1
  else cart.value.push(candidate)
}

function lineTotal(line: CartLine) {
  return (
    (line.product.price_ngwee + line.options.reduce((s, o) => s + o.price, 0)) *
    line.quantity
  )
}

function clearCart() {
  cart.value = []
  customer.name = ''
  customer.phone = ''
  customer.discount = ''
  customer.phone = ''
  known.value = null
  promo.code = ''
  promo.off = 0
  promo.message = ''
  lookedUp = ''
  checkedCode = ''
  checkedFood = -1
  placed.value = null
  receipt.value = null
}

async function placeOrder(approvedBy?: { email: string; password: string }) {
  if (!cart.value.length) return
  if (offline.value && reachable.value) await load()
  if (offline.value) {
    goOfflinePay()
    return
  }
  if (discountNgwee.value > 0 && customer.discountReason.trim().length < 2) {
    error.value = 'Say why the discount is given.'
    return
  }
  busy.value = true
  error.value = ''
  try {
    const body = {
      order_type: customer.order_type,
      customer_name: customer.name.trim(),
      customer_phone: customer.phone.trim(),
      discount_ngwee: discountNgwee.value,
      // Whatever is in the box goes to the server, even if the preview has
      // not come back yet. The server decides what the code is worth, and a
      // code it will not accept stops the order with the reason on screen,
      // so a typed code can never be silently dropped.
      promo_code: promo.code.trim(),
      lines: cart.value.map((line) => ({
        product_id: line.product.id,
        quantity: line.quantity,
        note: line.note.trim(),
        options: line.options.map((o) => ({ option_item_id: o.item.id })),
      })),
      discount_reason: customer.discountReason.trim(),
      approval: approvedBy ?? null,
    }
    placed.value = changing.value
      ? await api.put<Order>(`/sales/orders/${changing.value.id}`, body)
      : await api.createOrder(body)
    changing.value = null
    payment.confirmed = false
    payment.amount = ((placed.value.outstanding_ngwee ?? 0) / 100).toFixed(2)
    payment.tendered = ''
    payment.reference = ''
  } catch (e) {
    if (needsManager(e) && !approvedBy) {
      approval.what = (e as ApiError).message
      approval.error = ''
      approval.retry = async (a) => {
        await placeOrder(a)
        if (error.value) throw new ApiError(403, error.value)
      }
    } else if (approvedBy) {
      error.value = e instanceof ApiError ? e.message : 'Could not place the order.'
    } else if (e instanceof ApiError && e.status === 0 && !changing.value && (await startOfflineTill())) {
      // The network dropped just now. Nothing reached the server, so the
      // same basket goes through as an offline cash sale.
      goOfflinePay()
    } else {
      error.value = e instanceof ApiError ? e.message : 'Could not place the order.'
    }
  } finally {
    busy.value = false
  }
}

// The key a payment is sent with. Pressing Take payment again for the same
// payment (after a dropped connection) sends the same key, so the server
// records it once; any change to the payment makes a new key.
let payKey = ''
let payKeyFor = ''

async function pay() {
  if (!placed.value) return
  const amount = toNgwee(payment.amount || '')
  if (amount === null || amount <= 0) {
    error.value = 'Enter the amount being paid.'
    return
  }
  if (amount > owing.value) {
    error.value = `That is more than the ${kwacha(owing.value)} owed. Take ${kwacha(owing.value)} and give change from the drawer.`
    return
  }
  if (payment.method === 'card') {
    if (terminals.value.length > 1 && !cardMachine.value) {
      error.value = 'Choose which card machine took the payment.'
      return
    }
    if (!/^[A-Za-z0-9]{4,12}$/.test(payment.reference.trim())) {
      error.value = 'Type the approval code printed on the card machine\'s slip, for example 004512.'
      return
    }
    if (!payment.confirmed) {
      error.value = 'Tick the box once the card machine has printed APPROVED. If it said DECLINED, nothing is taken: ask for another card or another way to pay.'
      return
    }
  }
  busy.value = true
  error.value = ''
  try {
    const body: Record<string, unknown> = { method: payment.method, amount_ngwee: amount }
    if (payment.method === 'cash' && payment.tendered.trim()) {
      body.tendered_ngwee = toNgwee(payment.tendered)
    }
    if (payment.reference.trim()) body.reference = payment.reference.trim()
    if (payment.confirmed) body.confirmed = true
    if (payment.method === 'card' && cardMachine.value) body.terminal_id = cardMachine.value
    const fingerprint = JSON.stringify([placed.value.id, body])
    if (fingerprint !== payKeyFor) {
      payKey = crypto.randomUUID()
      payKeyFor = fingerprint
    }
    const updated = await api.takePayment(placed.value.id, body, payKey)
    payKeyFor = ''
    placed.value = updated
    if (updated.status === 'paid') {
      receipt.value = await api.receipt(updated.id)
      keepReceiptHeader(receipt.value)
      shift.value = await api.currentShift()
    } else {
      payment.amount = (updated.outstanding_ngwee / 100).toFixed(2)
      payment.tendered = ''
      payment.reference = ''
      payment.confirmed = false
    }
  } catch (e) {
    error.value = e instanceof ApiError && e.status === 0
      ? 'The connection dropped while the payment was being sent, so it may or may not have been recorded. Keep the money aside and press Take payment again once the connection is back: it will not be recorded twice, and the order shows as paid if it already went through.'
      : e instanceof ApiError ? e.message : 'Could not take the payment.'
  } finally {
    busy.value = false
  }
}

async function printReceipt() {
  // An offline sale's receipt counts its prints, so a second one says REPRINT.
  if (offlineReceipt.value) return printOffline(offlineReceipt.value, 'receipt')
  printMode.value = 'receipt'
  if (receipt.value && await printDirect(receiptBytes(receipt.value))) return
  await nextTick()
  window.print()
}

function startNextOrder() {
  note.value = ''
  loadHeld()
  cart.value = []
  customer.name = ''
  customer.phone = ''
  customer.discount = ''
  customer.phone = ''
  known.value = null
  promo.code = ''
  promo.off = 0
  promo.message = ''
  lookedUp = ''
  checkedCode = ''
  checkedFood = -1
  placed.value = null
  receipt.value = null
  offlineReceipt.value = null
  // Back online since that sale: the till returns to normal now.
  if (offline.value && reachable.value) load()
}
</script>

<template>
  <AppShell>
    <div class="screen-only">
      <h1>Till</h1>
      <p v-if="offline" class="notice offline-note">
        <b>Offline.</b> Cash sales only, at the menu prices from
        {{ menuKeptAt ? new Date(menuKeptAt).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'the last load' }}.
        Each sale is saved on this device and sent as soon as the server answers.
        No discounts, promotion codes or stamp cards until then. Card, mobile money and Lenco payments
        need the internet and are off: they never show as paid without the payment provider's answer.
        <template v-if="stockAsOf"><br />Stock figures are from
          {{ new Date(stockAsOf).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) }}, less what this
          till has sold since. Other tills' sales are not counted, so treat them as a guide.</template>
      </p>
      <section v-if="offline" class="panel offline-clock">
        <b>Clocking</b>
        <span class="muted small">
          <template v-if="myOfflineClock">Last on this till: clocked {{ myOfflineClock.kind }} at
            {{ new Date(myOfflineClock.at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka' }) }}
            · {{ myOfflineClock.state === 'waiting' ? 'not sent yet' : myOfflineClock.state === 'sent' ? 'recorded' : 'kept for an owner to check' }}</template>
          <template v-else>Clock in or out here while offline. It is signed by this till and sent when the server answers.</template>
        </span>
        <div class="row">
          <button class="btn-outline btn-small" @click="clockOfflineNow('in')">Clock in (offline)</button>
          <button class="btn-outline btn-small" @click="clockOfflineNow('out')">Clock out (offline)</button>
        </div>
        <p v-if="offlineClockNote" class="small">{{ offlineClockNote }}</p>
      </section>
      <p v-if="thermalNote" class="notice">{{ thermalNote }}</p>
      <section v-if="mayOpenOffline && !offline" class="panel held">
        <b>Open the till offline</b>
        <p class="muted small">Count the cash in the drawer. The owners will see that this till was opened offline,
          and its float is checked when the till is counted.</p>
        <div class="row">
          <input v-model="offlineFloat" class="input" inputmode="decimal" placeholder="Float in kwacha, e.g. 200"
                 aria-label="Float in kwacha" />
          <button class="btn-primary" @click="openTillOffline">Open the till offline</button>
        </div>
      </section>
      <section v-if="myWaiting.length" class="panel held">
        <b>On this device, waiting to send ({{ myWaiting.length }})</b>
        <ul class="waiting-list">
          <li v-for="s in myWaiting" :key="s.id">
            <span><b>{{ s.receipt_number }}</b> · {{ kwacha(s.charged_ngwee) }} ·
              {{ new Date(s.taken_at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) }}
              <span class="muted">· {{ s.lines.map((l) => `${l.quantity} × ${l.name}`).join(', ') }}</span></span>
            <span class="row">
              <button class="btn-quiet btn-small" @click="printOffline(s, 'receipt')">Reprint receipt</button>
              <button class="btn-quiet btn-small" @click="printOffline(s, 'ticket')">Reprint kitchen ticket</button>
            </span>
          </li>
        </ul>
      </section>
      <p v-if="error" class="error">{{ error }}</p>
      <p v-if="note && offline" class="notice">{{ note }}</p>

      <section v-if="myProblems.length" class="panel problems">
        <b>Offline sales the server could not take</b>
        <p class="muted">The cash is in the drawer. A manager enters each one by hand, then sets it aside here.</p>
        <ul>
          <li v-for="s in myProblems" :key="s.id">
            <span>
              <b>{{ s.receipt_number }}</b> · {{ s.user_name }} · {{ kwacha(s.charged_ngwee) }} ·
              {{ new Date(s.taken_at).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) }}
              <br /><span class="muted">{{ s.lines.map((l) => `${l.quantity} × ${l.name}`).join(', ') }}</span>
              <br /><span class="warn-note">{{ s.problem }}</span>
            </span>
            <span class="row">
              <button class="btn-quiet btn-small" @click="tryAgain(s.id)">Try again</button>
              <button v-if="session.can('cash.approve')" class="btn-quiet btn-small" @click="setAside(s.id)">Entered by hand, set aside</button>
            </span>
          </li>
        </ul>
      </section>
      <section v-if="recentlySent.length && !offline" class="panel problems">
        <b>Offline sales sent, with something to check</b>
        <ul>
          <li v-for="s in recentlySent" :key="s.id">
            <span><b>{{ s.receipt_number }}</b> is now <b>{{ s.order_number }}</b><br /><span class="muted">{{ s.notes.join(' ') }}</span></span>
          </li>
        </ul>
      </section>
      <p v-if="loading" class="muted">Loading…</p>

      <!-- no till open yet -->
      <section v-else-if="handover.doneTo" class="panel open-till">
        <b>Handed over to {{ handover.doneTo }}</b>
        <p class="muted">Your till is closed on your count. Sign out so {{ handover.doneTo }} can sign in and carry on.</p>
        <div class="row"><button class="btn-primary" @click="signOutForNext">Sign out</button></div>
      </section>

      <section v-else-if="!shift || !shift.is_open" class="panel open-till">
        <b>Open the till to start selling</b>
        <p class="muted">
          Count the float in the drawer and enter it. At the end of the shift the system works out
          what should be there and compares it with what you count.
        </p>
        <div class="row">
          <label class="field">
            Opening float
            <input v-model="openFloat" type="text" inputmode="decimal" />
          </label>
          <button class="btn-primary" :disabled="busy" @click="openTill">Open the till</button>
        </div>
        <label v-if="!clockedInAlready" class="check">
          <input v-model="clockWithTill" type="checkbox" /> Clock me in too
        </label>
        <p v-if="shift && !shift.is_open" class="muted">
          Last till closed by {{ shift.closed_by }}: expected {{ kwacha(shift.expected_ngwee ?? 0) }},
          counted {{ kwacha(shift.counted_ngwee ?? 0) }},
          {{ (shift.variance_ngwee ?? 0) === 0 ? 'exactly right' :
             (shift.variance_ngwee ?? 0) > 0 ? `${kwacha(shift.variance_ngwee ?? 0)} over` :
             `${kwacha(Math.abs(shift.variance_ngwee ?? 0))} short` }}.
        </p>
      </section>

      <template v-else>
        <OfflineReadiness v-if="!offline" :shift-open="!!shift?.is_open" />
        <section class="shift-bar panel">
          <div>
            <b>Till open</b>
            <span v-if="offline" class="muted">
              {{ shift.opened_by }} · {{ myWaiting.length }} offline sale{{ myWaiting.length === 1 ? '' : 's' }} waiting to send
            </span>
            <span v-else class="muted">
              {{ shift.opened_by }} · float {{ kwacha(shift.float_ngwee) }} ·
              {{ shift.orders }} order{{ shift.orders === 1 ? '' : 's' }} ·
              {{ kwacha(shift.sales_ngwee) }} taken
            </span>
          </div>
          <div v-if="!offline" class="bar-actions">
            <button v-if="myWaiting.length" class="btn-quiet btn-small" @click="syncNow()">Send waiting sales</button>
            <button v-if="session.can('cash.move')" class="btn-quiet btn-small" @click="cashMove.open = !cashMove.open">Cash drop or petty cash</button>
            <button class="btn-quiet btn-small" :disabled="myWaiting.length > 0" @click="handover.open = !handover.open; closing.open = false">Hand over</button>
            <button class="btn-quiet btn-small" :disabled="myWaiting.length > 0" :title="myWaiting.length ? 'Send the waiting offline sales first' : ''" @click="closing.open = !closing.open; handover.open = false">Close the till</button>
          </div>
        </section>
        <p v-if="cashMove.done" class="notice">{{ cashMove.done }}</p>

        <div v-if="cashMove.open" class="panel closing">
          <b>Cash out of, or into, the drawer</b>
          <p class="muted">Not a sale and not a refund. A manager confirms it, and it counts in your till straight away.</p>
          <div class="row">
            <label class="field">
              What
              <select v-model="cashMove.kind">
                <option value="drop">Drop to the safe</option>
                <option value="petty">Petty cash spent</option>
                <option value="added">Cash added from the safe</option>
              </select>
            </label>
            <label class="field">
              Amount
              <input v-model="cashMove.amount" type="text" inputmode="decimal" placeholder="0.00" />
            </label>
            <label class="field wide">
              {{ cashMove.kind === 'petty' ? 'What was bought' : 'Note' }}
              <input v-model="cashMove.reason" type="text" maxlength="200" :placeholder="cashMove.kind === 'petty' ? 'for example: 2 bags of ice' : 'for example: lunchtime drop'" />
            </label>
            <button class="btn-primary" :disabled="cashMove.saving" @click="moveCash">Record it</button>
            <button class="btn-quiet" @click="cashMove.open = false">Cancel</button>
          </div>
        </div>

        <div v-if="handover.open" class="panel closing">
          <b>Hand the till over</b>
          <p class="muted">
            Count the drawer and type the total. Your till closes on that count, and the next cashier's opens
            with it as their float. Orders not yet paid go across with the drawer. The next cashier types their
            own email and password here.
          </p>
          <div class="row">
            <label class="field">
              Counted
              <input v-model="handover.counted" type="text" inputmode="decimal" placeholder="0.00" />
            </label>
            <label v-if="handover.needsNote" class="field wide">
              What happened?
              <input v-model="handover.note" type="text" maxlength="300" />
            </label>
            <label class="field">
              Next cashier's email
              <input v-model="handover.email" type="email" autocomplete="off" />
            </label>
            <label class="field">
              Their password
              <input v-model="handover.password" type="password" autocomplete="off" />
            </label>
            <button class="btn-primary" :disabled="handover.saving || !handover.email || !handover.password" @click="handOver">Hand over</button>
            <button class="btn-quiet" @click="handover.open = false">Cancel</button>
          </div>
        </div>

        <div v-if="closing.open" class="panel closing">
          <b>Count the drawer</b>
          <p class="muted">
            Count every note and coin, float included, and type the total. The system compares it with what
            should be there only after you have entered it.
          </p>
          <div class="row">
            <label class="field">
              Counted
              <input v-model="closing.counted" type="text" inputmode="decimal" placeholder="0.00" />
            </label>
            <label v-if="closing.needsNote" class="field wide">
              What happened?
              <input v-model="closing.note" type="text" maxlength="300" placeholder="for example: gave K20 too much change" />
            </label>
            <button class="btn-primary" :disabled="closing.saving" @click="closeTill">Close the till</button>
            <button class="btn-quiet" @click="closing.open = false">Cancel</button>
          </div>
        </div>

        <section v-if="held.length && !placed && !receipt && !offline" class="panel held">
          <b>Waiting for payment</b>
          <ul>
            <li v-for="o in held" :key="o.id">
              <span><b>{{ o.number }}</b> <span class="muted">· {{ o.customer_name || 'Walk-in' }} · {{ kwacha(o.outstanding_ngwee) }}</span></span>
              <span class="row">
                <button class="btn-primary btn-small" @click="recall(o)">Take payment</button>
                <button class="btn-quiet btn-small" @click="change(o)">Change</button>
              </span>
            </li>
          </ul>
        </section>

        <!-- receipt, after payment -->
        <section v-if="receipt && offlineReceipt" class="panel done">
          <b>{{ offlineReceipt.receipt_number }} saved on this device</b>
          <p class="muted">
            {{ kwacha(offlineReceipt.charged_ngwee) }} cash
            <template v-if="receipt.change_ngwee">· change {{ kwacha(receipt.change_ngwee) }}</template>.
            Print the receipt for the customer and the ticket for the kitchen: the kitchen screen only
            sees this order once the connection is back.
          </p>
          <p class="muted">Digital receipt will be available when the connection returns.</p>
          <div class="row">
            <button class="btn-primary" @click="printReceipt">Print the receipt</button>
            <button class="btn-quiet" @click="printOffline(offlineReceipt, 'ticket')">Print the kitchen ticket</button>
            <button class="btn-quiet" @click="startNextOrder">Next order</button>
          </div>
        </section>

        <section v-else-if="receipt" class="panel done">
          <DigitalReceiptActions v-if="placed" :receipt="receipt" :order-id="placed.id" show-next
                                 @print="printReceipt" @next="startNextOrder" />
          <div v-else class="row">
            <button class="btn-quiet" @click="printReceipt">Print receipt</button>
            <button class="btn-primary" @click="startNextOrder">Next order</button>
          </div>
        </section>

        <!-- cash, taken offline -->
        <section v-else-if="offlinePay.open" class="panel paying">
          <header>
            <b>{{ kwacha(total) }} to pay, cash</b>
            <span class="muted">Offline: saved on this device and sent later</span>
          </header>
          <div class="pay-grid">
            <label class="field">
              Cash given
              <input v-model="offlinePay.tendered" type="text" inputmode="decimal" placeholder="optional" />
            </label>
            <div v-if="offlineChange" class="change">Change <b>{{ kwacha(offlineChange) }}</b></div>
            <button class="btn-primary" :disabled="offlinePay.saving" @click="takeOfflineCash">Take cash</button>
            <button class="btn-quiet" :disabled="offlinePay.saving" @click="offlinePay.open = false">Back</button>
          </div>
          <p class="muted">Mobile money and card need the connection, because the payment has to be matched.</p>
        </section>

        <!-- payment, after the order is placed -->
        <section v-else-if="placed" class="panel paying">
          <header>
            <b>{{ placed.number }} · {{ kwacha(owing) }} to pay</b>
            <span v-if="placed.paid_ngwee" class="muted">{{ kwacha(placed.paid_ngwee) }} already paid</span>
          </header>
          <div class="methods">
            <button
              v-for="m in methods"
              :key="m.id"
              class="method"
              :class="{ on: payment.method === m.id }"
              @click="payment.method = m.id"
            >
              {{ m.label }}
            </button>
          </div>
          <div class="pay-grid">
            <label class="field">
              Amount
              <input v-model="payment.amount" type="text" inputmode="decimal" />
            </label>
            <label v-if="payment.method === 'cash'" class="field">
              Cash given
              <input v-model="payment.tendered" type="text" inputmode="decimal" placeholder="optional" />
            </label>
            <!-- mobile money through Lenco: a prompt on the customer's phone -->
            <template v-if="usePrompt">
              <label class="field wide">
                Customer's mobile money number
                <input v-model="momo.phone" type="tel" inputmode="tel" autocomplete="off" placeholder="0971234567"
                       :disabled="promptWaiting" maxlength="16" />
                <small v-if="momoNetwork" class="ok-note">{{ NETWORK_NAME[momoNetwork] }} number</small>
                <small v-else-if="momoNumberOk" class="bad-note">Not a mobile money number</small>
              </label>
            </template>
            <template v-else-if="isMomo || payment.method === 'card'">
              <label v-if="payment.method === 'card' && terminals.length > 1" class="field">
                Card machine
                <select v-model="cardMachine">
                  <option value="" disabled>Choose</option>
                  <option v-for="t in terminals" :key="t.id" :value="t.id">{{ t.name }}</option>
                </select>
              </label>
              <label class="field wide">
                {{ payment.method === 'card' ? 'Approval code from the slip' : 'Transaction number' }}
                <input v-model="payment.reference" type="text" autocomplete="off"
                       :placeholder="payment.method === 'card' ? '004512' : 'MP26112412345'"
                       :maxlength="payment.method === 'card' ? 12 : 60" />
              </label>
              <label class="switch seen">
                <input v-model="payment.confirmed" type="checkbox" />
                {{ payment.method === 'card' ? 'The card machine printed APPROVED' : 'I have seen the message saying the money arrived' }}
              </label>
            </template>
            <div v-if="payment.method === 'cash' && changeDue" class="change">
              Change <b>{{ kwacha(changeDue) }}</b>
            </div>
            <button v-if="usePrompt" class="btn-primary" :disabled="momo.sending || promptWaiting || !momoNetwork" @click="sendPrompt">
              {{ momo.sending ? 'Sending…' : 'Send payment request' }}
            </button>
            <button v-else class="btn-primary" :disabled="busy" @click="pay">Take payment</button>
          </div>

          <!-- how card works, step by step -->
          <ol v-if="payment.method === 'card'" class="steps muted">
            <li>Key <b>{{ payment.amount ? 'K' + payment.amount : 'the amount' }}</b> into the card machine.</li>
            <li>The customer taps, inserts or swipes their card and types their PIN on the machine, never on the till.</li>
            <li>When the machine prints <b>APPROVED</b>, type the approval code from the slip and tick the box.</li>
            <li>If it says <b>DECLINED</b>, nothing has been taken: ask for another card or another way to pay.</li>
          </ol>

          <!-- the Lenco request, once sent -->
          <div v-if="usePrompt && collection" class="prompt" :class="collection.status">
            <template v-if="promptWaiting">
              <b>Waiting for the customer… {{ waitedSeconds }} s</b>
              <p>A request for <b>{{ kwacha(collection.amount_ngwee) }}</b> was sent to the number ending
                {{ collection.phone_last4 }}. Ask the customer to check their phone and enter their PIN
                <b>on their own phone</b>. Never ask for their PIN.</p>
              <p class="muted small">This screen updates by itself when the money arrives.</p>
              <div class="row">
                <button class="btn-outline btn-small" @click="checkPrompt()">Check now</button>
                <button class="btn-quiet btn-small" :disabled="waitedSeconds < 90" @click="stopPrompt">
                  {{ waitedSeconds < 90 ? `Stop waiting (in ${90 - waitedSeconds} s)` : 'Stop waiting' }}
                </button>
              </div>
            </template>
            <template v-else-if="collection.status === 'failed'">
              <b>Not paid</b>
              <p>{{ collection.reason || 'The customer did not approve it.' }} Nothing was taken.
                Check the number with the customer and send again, or take another way to pay.</p>
              <button class="btn-outline btn-small" @click="clearPrompt">Try again</button>
            </template>
            <template v-else-if="collection.status === 'abandoned'">
              <b>Stopped waiting</b>
              <p>If the customer approves it late, the system still checks it: it goes on this order, or a
                manager is told so the money can be returned. Send again or take another way to pay.</p>
              <button class="btn-outline btn-small" @click="clearPrompt">Done</button>
            </template>
            <template v-else-if="collection.status === 'needs_attention'">
              <b>A manager needs to look at this</b>
              <p>{{ collection.reason }} A manager has been told. Do not take the money again.</p>
            </template>
          </div>

          <p v-if="isMomo && lencoOn" class="muted small">
            <button class="link" @click="momo.manual = !momo.manual; clearPrompt()">
              {{ momo.manual ? 'Send a request to the customer\'s phone instead' : 'The customer already sent the money? Type the transaction number instead' }}
            </button>
          </p>
          <p v-else-if="isMomo" class="muted">
            The customer sends the money to the business number on their own phone; type the transaction
            number from the message so the money can be matched later.
          </p>
        </section>

        <!-- taking the order -->
        <div v-else class="till">
          <section class="menu-side">
            <div class="toolbar">
              <label class="field grow">
                Search
                <input v-model="search" type="text" placeholder="bowl, juice" />
              </label>
              <label class="field">
                Section
                <select v-model="selectedCategory">
                  <option value="">All</option>
                  <option v-for="c in categories" :key="c.id" :value="c.id">{{ c.name }}</option>
                </select>
              </label>
            </div>
            <ul class="grid">
              <li v-for="p in shown" :key="p.id">
                <button class="tile" :class="{ out: !p.is_available, pictured: photos[p.id] }" @click="choose(p)">
                  <img v-if="photos[p.id]" :src="photos[p.id]" alt="" />
                  <b>{{ p.name }}</b>
                  <span class="price">{{ kwacha(p.price_ngwee) }}</span>
                  <small v-if="!p.is_available">Sold out</small>
                  <small v-else-if="stockNote(p.id)" class="low">{{ stockNote(p.id) }}</small>
                  <small v-else-if="p.option_groups.length">{{ p.option_groups.length }} {{ p.option_groups.length === 1 ? 'choice' : 'choices' }}</small>
                </button>
              </li>
            </ul>
          </section>

          <aside ref="cartBox" class="cart panel">
            <b>{{ changing ? `Changing ${changing.number}` : 'Order' }}</b>
            <p v-if="!cart.length" class="muted">Tap an item to start.</p>
            <ul v-else class="lines">
              <li v-for="(line, index) in cart" :key="index">
                <div class="line-top">
                  <b>{{ line.product.name }}</b>
                  <span>{{ kwacha(lineTotal(line)) }}</span>
                </div>
                <p v-if="line.options.length" class="muted options">
                  {{ line.options.map((o) => o.item.name).join(', ') }}
                </p>
                <div class="line-actions">
                  <button class="btn-quiet btn-small step" :aria-label="`One fewer ${line.product.name}`" @click="line.quantity > 1 ? line.quantity-- : cart.splice(index, 1)">−</button>
                  <span>{{ line.quantity }}</span>
                  <button class="btn-quiet btn-small step" :aria-label="`One more ${line.product.name}`" @click="line.quantity++">+</button>
                  <input v-model="line.note" type="text" class="note" placeholder="no onion" />
                  <button class="btn-quiet btn-small" @click="cart.splice(index, 1)">Remove</button>
                </div>
              </li>
            </ul>

            <div class="who">
              <label class="field">
                Order
                <select v-model="customer.order_type">
                  <option value="takeaway">Takeaway</option>
                  <option value="eat_in">Eat in</option>
                </select>
              </label>
              <label class="field">
                Customer
                <input v-model="customer.name" type="text" placeholder="optional" />
              </label>
              <label class="field">
                Discount
                <input v-model="customer.discount" type="text" inputmode="decimal" placeholder="0.00" />
              </label>
              <label class="field">
                Phone (stamp card)
                <input
                  v-model="customer.phone"
                  type="tel"
                  placeholder="0976…"
                  @blur="lookUpCustomer"
                />
              </label>
              <label class="field">
                Promo code
                <input
                  v-model="promo.code"
                  type="text"
                  placeholder="STUDENT10"
                  style="text-transform: uppercase"
                  @blur="checkPromo"
                  @keydown.enter.prevent="checkPromo"
                />
              </label>
            </div>

            <label v-if="discountNgwee" class="field reason">
              Why the discount?
              <input v-model="customer.discountReason" type="text" maxlength="160" placeholder="for example: spilt drink, staff meal" />
            </label>

            <p v-if="promo.message" :class="promo.off ? 'notice' : 'warn-note'" style="margin: .5rem 0">{{ promo.message }}</p>

            <div v-if="known" class="stampcard">
              <div>
                <b>{{ known.name || 'Customer' }}</b>
                <span class="muted"> · {{ known.stamps }} of {{ known.stamps_needed }} stamps</span>
              </div>
              <div class="dots" aria-hidden="true">
                <i v-for="n in known.stamps_needed" :key="n" :class="{ on: n <= known.stamps }" />
              </div>
              <p v-if="known.free_ready" class="free">Card full: the cheapest bowl or burrito comes off when you go to payment.</p>
            </div>

            <dl class="totals">
              <div><dt>Subtotal</dt><dd>{{ kwacha(subtotal) }}</dd></div>
              <div v-if="discountNgwee"><dt>Discount</dt><dd>−{{ kwacha(discountNgwee) }}</dd></div>
              <div v-if="promo.off"><dt>{{ promo.code.toUpperCase() }}</dt><dd>−{{ kwacha(promo.off) }}</dd></div>
              <div class="grand"><dt>Total</dt><dd>{{ kwacha(total) }}</dd></div>
            </dl>

            <div class="row">
              <button class="btn-primary" :disabled="!cart.length || busy" @click="placeOrder()">
                {{ offline ? 'Take cash (offline)' : changing ? `Save ${changing.number} and pay` : 'Go to payment' }}
              </button>
              <button class="btn-quiet" :disabled="!cart.length" @click="clearCart(); changing = null">Clear</button>
            </div>
          </aside>
          <button v-if="cart.length && !cartInView" type="button" class="order-bar" @click="showOrder">
            <span>{{ itemCount }} {{ itemCount === 1 ? 'item' : 'items' }} · <b>{{ kwacha(total) }}</b></span>
            <span>View order</span>
          </button>
        </div>
      </template>

      <!-- choosing options -->
      <div v-if="building" class="builder-backdrop" @click.self="building = null">
        <section class="builder panel">
          <header>
            <b>{{ building.product.name }}</b>
            <button class="btn-quiet btn-small" @click="building = null">Close</button>
          </header>
          <div v-for="g in building.product.option_groups" :key="g.group_id" class="group">
            <div class="group-head">
              <b>{{ g.name }}</b>
              <span class="muted">{{ groupRule(g) }}</span>
              <span v-if="overIncluded(g)" class="over">+{{ kwacha(overIncluded(g) * (g.extra_ngwee ?? 0)) }} for {{ overIncluded(g) }} extra</span>
            </div>
            <ul class="options-grid">
              <li v-for="item in g.items" :key="item.id">
                <button
                  class="option"
                  :class="{ on: isChosen(g.group_id, item.id), out: !item.is_available }"
                  :disabled="!item.is_available"
                  @click="toggleOption(g, item)"
                >
                  {{ item.name }}
                  <small v-if="item.price_ngwee">+{{ kwacha(item.price_ngwee) }}</small>
                  <small v-else-if="!item.is_available">sold out</small>
                </button>
              </li>
            </ul>
          </div>
          <footer>
            <b>{{ kwacha(buildTotal) }}</b>
            <button class="btn-primary" :disabled="!buildReady" @click="confirmBuild">Add to the order</button>
          </footer>
        </section>
      </div>
    </div>

    <!-- what the printer gets -->
    <ManagerApproval
      v-if="approval.retry"
      :what="approval.what"
      :error="approval.error"
      @approve="approveWith"
      @cancel="approval.retry = null"
    />

    <div v-if="ticket && printMode === 'ticket'" class="print-only receipt ticket">
      <h2>KITCHEN TICKET<template v-if="ticket.reprint"> (REPRINT)</template></h2>
      <p>
        <b class="big">{{ ticket.sale.receipt_number }}</b><br />
        {{ new Date(ticket.sale.taken_at).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) }}<br />
        {{ ticket.sale.order_type.replace('_', ' ') }}<template v-if="ticket.sale.customer_name"> · {{ ticket.sale.customer_name }}</template><br />
        Cashier {{ ticket.sale.user_name }}
      </p>
      <table>
        <tbody>
          <tr v-for="(line, i) in ticket.sale.lines" :key="i">
            <td class="qty">{{ line.quantity }} ×</td>
            <td>
              <b>{{ line.name }}</b>
              <small v-if="line.option_names.length"><br />{{ line.option_names.join(', ') }}</small>
              <small v-if="line.note"><br />NOTE: {{ line.note }}</small>
            </td>
          </tr>
        </tbody>
      </table>
      <p class="footer">Taken offline. Not on the kitchen screen until the till reconnects.</p>
    </div>

    <div v-if="receipt && printMode === 'receipt'" class="print-only receipt" :class="'paper-' + (receipt.paper || '80mm')">
      <h2>{{ receipt.business }}</h2>
      <p>{{ receipt.address }}<br />{{ receipt.phone }}<template v-if="receipt.email"><br />{{ receipt.email }}</template><template v-if="receipt.tpin"><br />TPIN {{ receipt.tpin }}</template></p>
      <p><b>SALES RECEIPT</b></p>
      <p>
        Receipt No: {{ receipt.number }}<br />
        {{ receipt.at }}<br />
        {{ receipt.order_type }}<template v-if="receipt.customer"> · {{ receipt.customer }}</template>
      </p>
      <table>
        <tbody>
          <tr v-for="(line, i) in receipt.lines" :key="i">
            <td>
              {{ line.quantity }} × {{ line.name }}
              <small v-if="line.options.length"><br />{{ line.options.join(', ') }}</small>
              <small v-if="line.note"><br />{{ line.note }}</small>
            </td>
            <td class="r">{{ kwacha(line.total_ngwee, false) }}</td>
          </tr>
        </tbody>
      </table>
      <table class="sums">
        <tbody>
          <tr v-if="receipt.discount_ngwee">
            <td>Subtotal</td><td class="r">{{ kwacha(receipt.subtotal_ngwee, false) }}</td>
          </tr>
          <tr v-if="receipt.discount_ngwee">
            <td>Discount</td><td class="r">−{{ kwacha(receipt.discount_ngwee, false) }}</td>
          </tr>
          <tr class="grand"><td>TOTAL</td><td class="r">{{ kwacha(receipt.total_ngwee, false) }}</td></tr>
          <tr v-for="(p, i) in receipt.payments" :key="i">
            <td>{{ p.is_refund ? 'Refund' : p.label }}</td>
            <td class="r">{{ kwacha(p.amount_ngwee, false) }}</td>
          </tr>
          <tr v-if="receipt.change_ngwee">
            <td>Change</td><td class="r">{{ kwacha(receipt.change_ngwee, false) }}</td>
          </tr>
          <tr v-if="receipt.vat_ngwee"><td>VAT included</td><td class="r">{{ kwacha(receipt.vat_ngwee, false) }}</td></tr>
        </tbody>
      </table>
      <p><b>{{ receipt.status === 'paid' ? 'PAID' : receipt.status.toUpperCase() }}</b></p>
      <p class="footer"><template v-if="receipt.footer">{{ receipt.footer }}<br /></template>{{ receipt.thank_you || 'Thank you for choosing Green Buffet. We look forward to serving you again!' }}</p>
    </div>
  </AppShell>
</template>

<style scoped>
.open-till, .shift-bar, .closing, .done, .paying, .problems { margin-bottom: 1rem; }
.offline-note { margin: 0 0 1rem; }
.tile .low { color: var(--warn); font-weight: 700; }
.waiting-list { list-style: none; margin: .5rem 0 0; padding: 0; display: grid; gap: .5rem; }
.waiting-list li { display: flex; justify-content: space-between; gap: .5rem; flex-wrap: wrap; align-items: center; }
.problems ul { list-style: none; margin: .6rem 0 0; padding: 0; display: grid; gap: .6rem; }
.problems li { display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; border-top: 1px solid var(--line); padding-top: .6rem; }
.problems p { margin: .3rem 0 0; }
.shift-bar { display: flex; justify-content: space-between; align-items: center; gap: 1rem; flex-wrap: wrap; }
.shift-bar span { display: block; font-size: 0.84rem; }
.row { display: flex; gap: 0.6rem; align-items: end; flex-wrap: wrap; margin-top: 0.6rem; }
.open-till p, .closing p, .done p, .paying p { margin: 0.3rem 0 0; }

.till { display: grid; gap: 1rem; grid-template-columns: 1fr; align-items: start; }
.toolbar { display: flex; gap: 0.6rem; align-items: end; margin-bottom: 0.7rem; }
.toolbar .grow { flex: 1; }
.grid { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.5rem; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); }
.tile {
  width: 100%; min-height: 84px; text-align: left; background: var(--panel);
  border: 1px solid var(--line); border-radius: 14px; padding: 0.6rem 0.7rem;
  display: grid; gap: 0.15rem; align-content: start; font-weight: 400;
}
.tile img { width: calc(100% + 1.4rem); height: 66px; object-fit: cover; margin: -0.6rem -0.7rem 0.4rem; border-radius: 13px 13px 0 0; }
.tile.pictured { padding-top: 0.6rem; }
.tile b { font-size: 0.92rem; }
.tile .price { font-weight: 700; color: var(--green-mid); }
.tile small { font-size: 0.74rem; color: var(--muted); }
.tile.out { opacity: 0.5; }

.cart { position: sticky; top: 1rem; }
.cart > b { display: block; margin-bottom: 0.5rem; }
.lines { list-style: none; margin: 0 0 0.8rem; padding: 0; display: grid; gap: 0.6rem; }
.lines li { border-bottom: 1px solid var(--line); padding-bottom: 0.5rem; }
.line-top { display: flex; justify-content: space-between; gap: 0.6rem; }
.options { margin: 0.1rem 0; font-size: 0.8rem; }
.line-actions { display: flex; gap: 0.35rem; align-items: center; margin-top: 0.3rem; flex-wrap: wrap; }
.line-actions .note { flex: 1 1 6rem; min-width: 0; min-height: 32px; font-size: 0.82rem; padding: 0.3rem 0.45rem; }
.line-actions .step { width: 32px; padding: 0; justify-content: center; }
.line-top span { white-space: nowrap; font-variant-numeric: tabular-nums; }
.who { display: grid; gap: 0.5rem; grid-template-columns: 1fr 1fr; margin-bottom: 0.7rem; }
.who .field:first-child { grid-column: span 2; }
.totals { margin: 0; display: grid; gap: 0.2rem; }
.totals > div { display: flex; justify-content: space-between; }
.totals dt, .totals dd { margin: 0; font-size: 0.9rem; }
.totals .grand dt, .totals .grand dd { font-weight: 800; font-size: 1.1rem; }

.methods { display: flex; gap: 0.4rem; flex-wrap: wrap; margin: 0.7rem 0; }
.method { background: var(--paper); color: var(--ink); border: 1.5px solid var(--line); border-radius: 999px; min-height: 44px; padding: .45rem 1rem; font-weight: 700; cursor: pointer; }
.method:hover { border-color: var(--green); }
.method.on { background: var(--green); color: var(--green-ink); border-color: var(--green); }
.pay-grid { display: flex; gap: 0.7rem; align-items: end; flex-wrap: wrap; }
.pay-grid .wide { min-width: 14rem; }
.change { padding-bottom: 0.4rem; font-size: 0.95rem; }
.ok-note { color: var(--green-mid); font-weight: 700; }
.bad-note { color: var(--danger); font-weight: 700; }
.steps { margin: .8rem 0 0; padding-left: 1.2rem; display: grid; gap: .25rem; font-size: .9rem; }
.prompt { margin-top: .9rem; padding: .9rem 1rem; border-radius: 14px; border: 1.5px solid var(--line); background: var(--panel); }
.prompt.pending, .prompt.requested, .prompt.pay-offline { border-color: var(--green); }
.prompt.failed, .prompt.needs_attention { border-color: var(--danger); }
.prompt p { margin: .35rem 0; }
.prompt .row { display: flex; gap: .5rem; flex-wrap: wrap; margin-top: .4rem; }
.link { background: none; border: 0; padding: 0; color: var(--green-mid); text-decoration: underline; cursor: pointer; font: inherit; }
.paying header { display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }

.builder-backdrop {
  position: fixed; inset: 0; background: rgba(12, 30, 16, 0.45);
  display: grid; place-items: center; padding: 1rem; z-index: 20;
}
.builder { max-width: 560px; width: 100%; max-height: 86vh; overflow-y: auto; }
.builder > header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.6rem; }
.group { border-top: 1px solid var(--line); padding-top: 0.6rem; margin-top: 0.6rem; }
.group-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 0.2rem 0.6rem; }
.group-head span { font-size: 0.8rem; }
.options-grid { list-style: none; margin: 0.5rem 0 0; padding: 0; display: grid; gap: 0.4rem; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); }
.option { width: 100%; background: var(--paper); color: var(--ink); border: 1.5px solid var(--line); text-align: left; font-weight: 400; }
.option.on { background: var(--leaf-soft); border-color: var(--green); color: var(--green-deep); font-weight: 700; }
.over { color: var(--warn); font-weight: 700; font-size: .85rem; }
.option.out { opacity: 0.45; }
.option small { display: block; font-size: 0.74rem; color: var(--muted); }
.builder > footer { display: flex; justify-content: space-between; align-items: center; margin-top: 1rem; }
.builder > footer b { font-size: 1.2rem; }

.print-only { display: none; }

/* Phones: the order is under the menu; this bar stays at the bottom. */
.order-bar {
  position: sticky; bottom: max(0.75rem, env(safe-area-inset-bottom)); z-index: 5;
  display: flex; justify-content: space-between; align-items: center; gap: 1rem;
  width: 100%; min-height: 52px; padding: 0.6rem 1.1rem; border: 0; border-radius: 999px;
  background: var(--green); color: var(--green-ink); font-weight: 800; font-size: 1rem;
  box-shadow: var(--shadow); cursor: pointer;
}
.order-bar b { font-variant-numeric: tabular-nums; }

/* Tablets (portrait included) and up: menu and order side by side. */
@media (min-width: 720px) {
  .till { grid-template-columns: minmax(0, 1fr) 300px; }
  .grid { grid-template-columns: repeat(auto-fill, minmax(135px, 1fr)); }
  .order-bar { display: none; }
  .cart { max-height: calc(100dvh - 6rem); overflow-y: auto; }
}
@media (min-width: 1100px) {
  .till { grid-template-columns: minmax(0, 1fr) 360px; }
}

/* The receipt fits an 80 mm till roll; on A4 it prints at the top left. */
@page { margin: 4mm; }
@media print {
  .screen-only { display: none !important; }
  .print-only { display: block; font-family: 'Courier New', monospace; width: 72mm; color: #000; background: #fff; }
  /* Paper sizes chosen in Settings (1.48.0): 58 mm and 80 mm thermal rolls, or A4. */
  .print-only.paper-58mm { width: 48mm; }
  .print-only.paper-58mm .receipt, .print-only.paper-58mm table { font-size: 0.7rem; }
  .print-only.paper-a4 { width: 120mm; margin: 12mm auto; font-family: Arial, Helvetica, sans-serif; }
  .print-only.paper-a4 table, .print-only.paper-a4 p { font-size: 0.95rem !important; }
  .print-only * { color: #000 !important; }
  .receipt h2 { text-align: center; margin: 0 0 0.3rem; font-size: 1.1rem; }
  .receipt p { margin: 0.3rem 0; font-size: 0.78rem; text-align: center; }
  .receipt table { width: 100%; border-collapse: collapse; font-size: 0.78rem; margin-top: 0.4rem; }
  .receipt td { padding: 0.12rem 0; vertical-align: top; border: 0; }
  .receipt .r { text-align: right; white-space: nowrap; }
  .receipt .sums { border-top: 1px dashed #000; margin-top: 0.4rem; padding-top: 0.3rem; }
  .receipt .grand td { font-weight: 700; font-size: 0.92rem; padding-top: 0.2rem; }
  .receipt small { font-size: 0.68rem; }
  .receipt .footer { margin-top: 0.6rem; border-top: 1px dashed #000; padding-top: 0.3rem; }
  .ticket .big { font-size: 1.4rem; }
  .ticket td { font-size: 0.95rem; }
  .ticket .qty { width: 2.2rem; font-weight: 700; }
}
.bar-actions { display: flex; gap: .5rem; flex-wrap: wrap; }
.held ul { list-style: none; margin: .5rem 0 0; padding: 0; display: grid; gap: .4rem; }
.held li { display: flex; justify-content: space-between; align-items: center; gap: .6rem; flex-wrap: wrap; }
.held .row { margin: 0; }
.reason { margin-top: .4rem; }
.seen { white-space: normal; grid-column: 1 / -1; }
.stampcard { background: var(--leaf-soft); border-radius: 12px; padding: .7rem .85rem; margin: .6rem 0; display: grid; gap: .45rem; }
.stampcard .dots { display: flex; gap: .3rem; flex-wrap: wrap; }
.stampcard .dots i { width: 18px; height: 18px; border-radius: 50%; border: 2px solid var(--green); background: transparent; }
.stampcard .dots i.on { background: var(--green); }
.stampcard .free { margin: 0; color: var(--green-deep); font-weight: 700; font-size: .9rem; }
</style>
