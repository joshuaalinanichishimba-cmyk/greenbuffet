/**
 * Selling cash when the server cannot be reached.
 *
 * The till keeps three things on the device:
 * - the menu and prices from the last time it loaded, so the screen still
 *   works with the network down;
 * - whose till is open (the shift), read from the server each time the till
 *   loads;
 * - the cash sales taken while offline, each with its own id made here
 *   before anything is sent.
 *
 * When the server answers again, the waiting sales are sent one at a time,
 * oldest first. The server records an id once, so a sale sent twice (a
 * dropped reply, a second tab) is still one sale. A sale is only removed
 * from this device after the server has said it has it.
 *
 * Everything is kept in IndexedDB, which survives closing the browser and
 * restarting the computer. Nothing secret is kept: no passwords, no codes.
 * Each sale is encrypted (AES-GCM) with a key the browser made on this
 * device and will not export, so a copy of the browser's files elsewhere is
 * unreadable. IndexedDB is still not guaranteed forever: clearing the
 * browser's data, a lost or broken device, or the browser evicting storage
 * when the disk is full would lose sales not yet sent. The till asks the
 * browser to keep this storage (persistent storage) and warns when space is
 * short; OFFLINE-OPERATIONS-GUIDE.md says what that does and does not cover.
 *
 * Version 2 of the local database adds three stores (the device's key,
 * offline passes, and the device's event record). Upgrading only adds:
 * sales waiting to be sent are never touched by an update.
 */
import { computed, ref } from 'vue'
import { ApiError, api, type MenuCategory, type MenuProduct, type Order, type Receipt } from './api'

export interface OfflineLine {
  product_id: string
  quantity: number
  note: string
  options: { option_item_id: string }[]
  // for the receipt and the waiting list only; the server prices it again
  name: string
  option_names: string[]
  total_ngwee: number
}

export interface OfflineSale {
  id: string
  user_id: string
  user_name: string
  shift_id: string
  receipt_number: string
  taken_at: string
  order_type: string
  customer_name: string
  note: string
  lines: OfflineLine[]
  charged_ngwee: number
  tendered_ngwee: number | null
  // filled in as it is sent
  state: 'waiting' | 'problem'
  problem: string
  tries: number
  // When the sale was taken after an offline unlock: the device, the signed
  // pass and the device's signature over the sale, checked by the server.
  device_id?: string
  grant_id?: string
  signature?: string
  // How many times the receipt and the kitchen ticket were printed, so a
  // second print says REPRINT.
  receipt_prints?: number
  ticket_prints?: number
  // Set when the till itself was opened offline (owners must allow it).
  offline_shift?: { opened_at: string; float_ngwee: number }
}

export interface SentSale {
  id: string
  receipt_number: string
  order_number: string
  notes: string[]
  at: string
}

// ---- IndexedDB, kept small --------------------------------------------------

const DB_NAME = 'gb-offline'
export const DB_VERSION = 2
let opening: Promise<IDBDatabase> | null = null

function database(): Promise<IDBDatabase> {
  if (opening) return opening
  opening = new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION)
    req.onupgradeneeded = () => {
      // Each step only creates what is missing; nothing is ever cleared.
      const db = req.result
      if (!db.objectStoreNames.contains('sales')) db.createObjectStore('sales', { keyPath: 'id' })
      if (!db.objectStoreNames.contains('kept')) db.createObjectStore('kept')
      if (!db.objectStoreNames.contains('device')) db.createObjectStore('device')
      if (!db.objectStoreNames.contains('passes')) db.createObjectStore('passes', { keyPath: 'user_id' })
      if (!db.objectStoreNames.contains('events')) db.createObjectStore('events', { keyPath: 'id' })
    }
    // Another tab still has the old version open: it is asked to let go.
    req.onblocked = () => undefined
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => {
      opening = null
      reject(req.error)
    }
  })
  return opening
}

async function tx<T>(store: string, mode: IDBTransactionMode, work: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await database()
  return new Promise((resolve, reject) => {
    const t = db.transaction(store, mode)
    const req = work(t.objectStore(store))
    t.oncomplete = () => resolve(req.result)
    t.onerror = () => reject(t.error)
    t.onabort = () => reject(t.error)
  })
}

/** Direct access for the device's key and passes (offlineDevice.ts). A
 * CryptoKey can be stored as it is, so these do not copy through JSON. */
export const store = {
  put: (name: string, value: unknown, key?: IDBValidKey) =>
    tx(name, 'readwrite', (s) => (key === undefined ? s.put(value) : s.put(value, key))),
  get: <T>(name: string, key: IDBValidKey) => tx(name, 'readonly', (s) => s.get(key)) as Promise<T | undefined>,
  all: <T>(name: string) => tx(name, 'readonly', (s) => s.getAll()) as Promise<T[]>,
  remove: (name: string, key: IDBValidKey) => tx(name, 'readwrite', (s) => s.delete(key)),
}

export async function keep<T>(name: string, value: T): Promise<void> {
  try {
    await tx('kept', 'readwrite', (s) => s.put(JSON.parse(JSON.stringify(value)), name))
  } catch {
    /* storage blocked: the till still works while online */
  }
}

export async function kept<T>(name: string): Promise<T | null> {
  try {
    return ((await tx('kept', 'readonly', (s) => s.get(name))) as T | undefined) ?? null
  } catch {
    return null
  }
}

// ---- waiting sales are kept encrypted ---------------------------------------------
//
// Each waiting sale is stored encrypted with AES-GCM. The key is made by the
// browser on this device as non-extractable and kept beside the sales: the
// browser will use it but never hand it out, so copying the database files
// to another machine does not make the sales readable there. Someone using
// this browser on this device can still read them through the app, which is
// the point: this protects a copied or stolen disk, not an open till.
// Only the id, the time and who took it stay readable, so the list can be
// sorted and sent without opening every sale.
interface StoredSale {
  id: string
  taken_at: string
  user_id: string
  iv?: string
  data?: string
}

async function saleKey(): Promise<CryptoKey> {
  const existing = await tx('device', 'readonly', (s) => s.get('sale-key')) as CryptoKey | undefined
  if (existing) return existing
  const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
  await tx('device', 'readwrite', (s) => s.put(key, 'sale-key'))
  return key
}

const b64 = (bytes: ArrayBuffer | Uint8Array) => {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes)
  let text = ''
  arr.forEach((b) => (text += String.fromCharCode(b)))
  return btoa(text)
}
const unb64 = (text: string) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0))

/** Asks the browser to wake the app when the connection is back, where it
 * can (see public/sw.js). Harmless where it cannot. */
async function askForBackgroundSend(): Promise<void> {
  try {
    const reg = await navigator.serviceWorker?.ready
    const sync = (reg as ServiceWorkerRegistration & { sync?: { register: (tag: string) => Promise<void> } })?.sync
    await sync?.register('gb-send-sales')
  } catch {
    /* not supported here: the app sends when it is open */
  }
}

async function putSale(sale: OfflineSale): Promise<void> {
  const plain = new TextEncoder().encode(JSON.stringify(sale))
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const data = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await saleKey(), plain)
  const row: StoredSale = { id: sale.id, taken_at: sale.taken_at, user_id: sale.user_id, iv: b64(iv), data: b64(data) }
  await tx('sales', 'readwrite', (s) => s.put(row))
  if (sale.state === 'waiting') askForBackgroundSend().catch(() => undefined)
}

async function readSale(row: StoredSale & Partial<OfflineSale>): Promise<OfflineSale> {
  if (!row.data || !row.iv) return row as OfflineSale // kept before encryption (1.30.0)
  try {
    const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: unb64(row.iv) }, await saleKey(), unb64(row.data))
    return JSON.parse(new TextDecoder().decode(plain)) as OfflineSale
  } catch {
    // Never dropped: shown as a problem for a manager, who enters it by hand.
    return {
      id: row.id, taken_at: row.taken_at, user_id: row.user_id, user_name: '', shift_id: '', receipt_number: '?',
      order_type: 'takeaway', customer_name: '', note: '', lines: [], charged_ngwee: 0, tendered_ngwee: null,
      state: 'problem', problem: 'This sale cannot be read on this device. Enter it by hand from the paper receipt.',
      tries: 0,
    } as unknown as OfflineSale
  }
}

/** Encrypts sales kept before encryption existed. Run once at start-up. */
async function encryptOldSales(): Promise<void> {
  const rows = (await tx('sales', 'readonly', (s) => s.getAll())) as (StoredSale & Partial<OfflineSale>)[]
  for (const row of rows) if (!row.data) await putSale(row as OfflineSale)
}

async function allSales(): Promise<OfflineSale[]> {
  try {
    const rows = (await tx('sales', 'readonly', (s) => s.getAll())) as (StoredSale & Partial<OfflineSale>)[]
    const sales = await Promise.all(rows.map(readSale))
    return sales.sort((a, b) => a.taken_at.localeCompare(b.taken_at))
  } catch {
    return []
  }
}

// ---- reachable or not -------------------------------------------------------

/** False while the server cannot be reached. */
export const reachable = ref(true)
/** Sales on this device not yet recorded by the server, for everyone. */
export const waiting = ref<OfflineSale[]>([])
/** Sales the server recorded in this session, newest first, for the till to show. */
export const sent = ref<SentSale[]>([])
export const syncing = ref(false)
/** When the server last answered, and when sales were last all sent. */
export const lastReached = ref<string>('')
export const lastSynced = ref<string>('')
export const lastSyncError = ref<string>('')

export const waitingCount = computed(() => waiting.value.length)
export const waitingNgwee = computed(() => waiting.value.reduce((t, s) => t + s.charged_ngwee, 0))
export const problemCount = computed(() => waiting.value.filter((s) => s.state === 'problem').length)

async function refreshWaiting() {
  waiting.value = await allSales()
}

/** Called by the API client after every request, so the till knows at once. */
export function markReachable(ok: boolean) {
  const was = reachable.value
  reachable.value = ok
  if (ok) lastReached.value = new Date().toISOString()
  if (ok && !was) syncNow().catch(() => undefined)
  if (!ok) startWatching()
  if (!ok && was) outageBegan().catch(() => undefined)
  if (ok) outageEnded().catch(() => undefined)
}

// ---- outages ------------------------------------------------------------------
// When the server stops answering, the time is written down on the device
// (so a restart in the middle does not lose it). When it answers again, the
// outage is recorded with its length and sent with the device's other events,
// for the Offline selling and outages page in Business analytics. Short blips
// under a minute are not recorded.
const OUTAGE_KEY = 'outage-start'
const OUTAGE_MIN_SECONDS = 60
let outageHook: ((startedAt: string, seconds: number) => Promise<void>) | null = null
export function onOutage(fn: typeof outageHook) {
  outageHook = fn
}

async function outageBegan() {
  if (!(await kept<string>(OUTAGE_KEY))) await keep(OUTAGE_KEY, new Date().toISOString())
}

let closing = false
async function outageEnded() {
  if (closing) return
  closing = true
  try {
    const began = await kept<string>(OUTAGE_KEY)
    if (!began) return
    const seconds = Math.round((Date.now() - Date.parse(began)) / 1000)
    if (seconds >= OUTAGE_MIN_SECONDS && outageHook) await outageHook(began, seconds)
    await keep(OUTAGE_KEY, null)
  } finally {
    closing = false
  }
}

// While offline, the server is asked whether it is back: soon at first, then
// less and less often (5 s, 10 s, 20 s, 40 s, then every minute), one check at
// a time. Before 1.37.0 it was a fixed 15 seconds, and a slow answer could
// leave several checks waiting at once on a weak line. The phone saying its
// network is back, or the app being opened again, asks straight away.
// A cheap request with no sign-in, so it works even if the session ended in
// the meantime. Nothing is sent just to keep the server awake.
const FIRST_CHECK_MS = 5_000
const MOST_CHECK_MS = 60_000
let watcher: number | null = null
let watching = false
let nextGap = FIRST_CHECK_MS
let checking = false

async function checkNow() {
  if (!watching || checking) return
  checking = true
  try {
    await api.health()
    stopWatching()
    markReachable(true)
  } catch {
    nextGap = Math.min(nextGap * 2, MOST_CHECK_MS)
    schedule()
  } finally {
    checking = false
  }
}
function schedule() {
  if (!watching) return
  if (watcher !== null) window.clearTimeout(watcher)
  watcher = window.setTimeout(() => {
    watcher = null
    if (document.visibilityState === 'hidden') {
      schedule()           // asked again when the app is opened
      return
    }
    void checkNow()
  }, nextGap)
}
function askSoon() {
  if (!watching) return
  nextGap = FIRST_CHECK_MS
  if (watcher !== null) window.clearTimeout(watcher)
  watcher = null
  void checkNow()
}
function onVisible() {
  if (document.visibilityState === 'visible') askSoon()
}
function startWatching() {
  if (watching) return
  watching = true
  nextGap = FIRST_CHECK_MS
  window.addEventListener('online', askSoon)
  document.addEventListener('visibilitychange', onVisible)
  schedule()
}
function stopWatching() {
  watching = false
  if (watcher !== null) window.clearTimeout(watcher)
  watcher = null
  window.removeEventListener('online', askSoon)
  document.removeEventListener('visibilitychange', onVisible)
}

// ---- the menu and the open till, kept for when the network drops -----------

export interface Ready {
  shift_id: string | null
  user_id: string
  user_name: string
  // How many of each product the stock on record could make when the till
  // last loaded, and when that was. A guide only (see offline.py).
  portions_left?: Record<string, number>
  stock_as_of?: string
}

export async function keepMenu(categories: MenuCategory[], products: MenuProduct[]) {
  await keep('menu', { categories, products, at: new Date().toISOString() })
}

export async function keptMenu() {
  return kept<{ categories: MenuCategory[]; products: MenuProduct[]; at: string }>('menu')
}

export async function keepReady(ready: Ready) {
  await keep(`ready-${ready.user_id}`, ready)
}

/** A till opened offline by this person, until the server has it. */
export interface OfflineShift { id: string; opened_at: string; float_ngwee: number }
export async function keepOfflineShift(userId: string, shift: OfflineShift | null) {
  await keep(`offline-shift-${userId}`, shift)
}
export async function keptOfflineShift(userId: string) {
  return kept<OfflineShift>(`offline-shift-${userId}`)
}

export async function keptReady(userId: string) {
  return kept<Ready>(`ready-${userId}`)
}

/** The business details printed at the top of a receipt. */
export async function keepReceiptHeader(r: Receipt) {
  await keep('receipt-header', { business: r.business, address: r.address, phone: r.phone, tpin: r.tpin ?? '', footer: r.footer })
}

export async function keptReceiptHeader() {
  return kept<{ business: string; address: string; phone: string; tpin: string; footer: string }>('receipt-header')
}

// ---- taking and sending sales ---------------------------------------------

/** The short number on the customer's receipt: T-1, T-2 … per device, per day. */
async function nextReceiptNumber(): Promise<string> {
  // The restaurant's day, not UTC's: the count restarts at midnight in Kitwe.
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Lusaka' })
  const counter = (await kept<{ day: string; n: number }>('receipt-counter')) ?? { day: today, n: 0 }
  const n = counter.day === today ? counter.n + 1 : 1
  await keep('receipt-counter', { day: today, n })
  return `T-${n}`
}

/** Set by offlineDevice.ts: signs a sale with the device key under the
 * person's offline pass, when there is one. */
let signer: ((sale: OfflineSale) => Promise<Partial<OfflineSale>>) | null = null
export function useSaleSigner(fn: typeof signer) {
  signer = fn
}

export async function takeOfflineSale(
  sale: Omit<OfflineSale, 'id' | 'receipt_number' | 'taken_at' | 'state' | 'problem' | 'tries'>,
): Promise<OfflineSale> {
  let full: OfflineSale = {
    ...sale,
    id: crypto.randomUUID(),
    receipt_number: await nextReceiptNumber(),
    taken_at: new Date().toISOString(),
    state: 'waiting',
    problem: '',
    tries: 0,
    receipt_prints: 0,
    ticket_prints: 0,
  }
  if (signer) {
    try {
      full = { ...full, ...(await signer(full)) }
    } catch {
      /* no usable pass: the sale is still taken and the server is told so */
    }
  }
  // Written before the receipt is shown. If this fails the sale is not taken.
  await putSale(JSON.parse(JSON.stringify(full)))
  await refreshWaiting()
  return full
}

let running: Promise<void> | null = null

/**
 * Sends this person's waiting sales. Someone else's wait for them to sign
 * in, because the server puts a sale on the till of whoever took it.
 */
export function syncNow(userId?: string): Promise<void> {
  if (running) return running
  running = (async () => {
    syncing.value = true
    let stopped = false
    try {
      const me = userId ?? currentUserId
      if (!me) return
      for (const sale of await allSales()) {
        // A manager also sends sales for others (for example a cashier who
        // has gone home or whose account was stopped); the server checks
        // that they may and marks such sales for the owners.
        if (sale.state === 'problem' || (sale.user_id !== me && !sendForOthers)) continue
        try {
          const out = await api.post<{ order: Order; already: boolean; notes: string[] }>('/sales/offline/sales', {
            id: sale.id,
            taken_at: sale.taken_at,
            shift_id: sale.shift_id,
            receipt_number: sale.receipt_number,
            order_type: sale.order_type,
            customer_name: sale.customer_name,
            note: sale.note,
            charged_ngwee: sale.charged_ngwee,
            tendered_ngwee: sale.tendered_ngwee,
            lines: sale.lines.map((l) => ({ product_id: l.product_id, quantity: l.quantity, note: l.note, options: l.options })),
            device_id: sale.device_id ?? null,
            grant_id: sale.grant_id ?? null,
            signature: sale.signature ?? null,
            offline_shift_opened_at: sale.offline_shift?.opened_at ?? null,
            offline_shift_float_ngwee: sale.offline_shift?.float_ngwee ?? null,
          })
          await tx('sales', 'readwrite', (s) => s.delete(sale.id))
          sent.value = [
            { id: sale.id, receipt_number: sale.receipt_number, order_number: out.order.number, notes: out.notes, at: new Date().toISOString() },
            ...sent.value,
          ].slice(0, 30)
        } catch (e) {
          if (!(e instanceof ApiError) || e.status === 0) {
            // The network is down again: stop and wait. The same id is used
            // next time, so a sale the server saved before the reply was
            // lost is still one sale.
            stopped = true
            lastSyncError.value = 'The connection dropped while sending.'
            break
          }
          if (e.status === 401 || e.status === 423 || e.status === 428 || e.status === 429 || e.status >= 500) {
            stopped = true
            lastSyncError.value = e.status >= 500 ? 'The server had a problem; it is tried again shortly.' : e.message
            break
          }
          // Someone else's sale that this person may not send: left for them.
          if (e.status === 403 && sale.user_id !== me) continue
          // The server read it and said no (a week old, someone else's till,
          // an item that no longer exists). Kept, marked, and not sent again
          // until someone looks at it.
          const marked: OfflineSale = { ...sale, state: 'problem', problem: e.message, tries: sale.tries + 1 }
          await putSale(marked)
        }
      }
      if (!stopped) {
        lastSynced.value = new Date().toISOString()
        lastSyncError.value = ''
      }
    } finally {
      await refreshWaiting()
      syncing.value = false
      running = null
      afterSync?.(!stopped)
    }
  })()
  return running
}

/** Set by offlineDevice.ts: reports to the server after each send. */
let afterSync: ((ok: boolean) => void) | null = null
export function onAfterSync(fn: typeof afterSync) {
  afterSync = fn
}

/** Counts a print of a waiting sale's receipt or kitchen ticket; returns
 * how many times it had been printed before (0 for the original). */
export async function countPrint(id: string, what: 'receipt' | 'ticket'): Promise<number> {
  const sale = (await allSales()).find((s) => s.id === id)
  if (!sale) return 0
  const field = what === 'receipt' ? 'receipt_prints' : 'ticket_prints'
  const before = sale[field] ?? 0
  await putSale({ ...sale, [field]: before + 1 })
  await refreshWaiting()
  return before
}

/** Puts a sale marked as a problem back in line, after the cause is fixed. */
export async function tryAgain(id: string) {
  const sale = (await allSales()).find((s) => s.id === id)
  if (!sale) return
  await putSale({ ...sale, state: 'waiting', problem: '' })
  await refreshWaiting()
  await syncNow()
}

/**
 * Removes a problem sale once a manager has entered it by hand. Only for a
 * sale the server has refused; a waiting sale cannot be removed here.
 */
export async function setAside(id: string) {
  const sale = (await allSales()).find((s) => s.id === id)
  if (!sale || sale.state !== 'problem') return
  await tx('sales', 'readwrite', (s) => s.delete(id))
  await refreshWaiting()
}

let currentUserId = ''
let sendForOthers = false
let timer: number | null = null
let listening = false

// Listening starts as soon as this file loads, before anyone is signed in:
// the very first request (checking the saved sign-in) may be the one that
// finds the server gone, and that must not be missed.
function listen() {
  if (listening || typeof window === 'undefined') return
  listening = true
  // The API client says when a request failed to reach the server, or got
  // through after failing. The browser's own online/offline events only
  // know about the network card, not whether the server answers, so they
  // only start a check.
  window.addEventListener('gb-reachable', (e) => markReachable((e as CustomEvent<boolean>).detail))
  window.addEventListener('online', () => api.health().then(() => markReachable(true), () => undefined))
  window.addEventListener('offline', () => markReachable(false))
  // The service worker's background "sync" wakes the app to send.
  navigator.serviceWorker?.addEventListener('message', (e) => {
    if (e.data === 'gb-send-sales') {
      api.health().then(() => markReachable(true), () => undefined).finally(() => syncNow().catch(() => undefined))
    }
  })
  // What is waiting on this device is known from the start, whoever (if
  // anyone) is signed in: the offline sign-in screen and the till show it.
  encryptOldSales().catch(() => undefined).finally(() => refreshWaiting().catch(() => undefined))
  // An outage still open from before the app was closed ends at the first
  // answer from the server.
  kept<string>(OUTAGE_KEY).then((began) => {
    if (began) api.health().then(() => markReachable(true), () => markReachable(false))
  }).catch(() => undefined)
}
listen()

/** Starts the background sending for the person signed in. */
export function startOffline(userId: string, mayApprove = false) {
  currentUserId = userId
  sendForOthers = mayApprove
  refreshWaiting()
  listen()
  if (timer === null) {
    timer = window.setInterval(() => {
      if (reachable.value && waiting.value.some((s) => (s.user_id === currentUserId || sendForOthers) && s.state === 'waiting')) {
        syncNow().catch(() => undefined)
      }
    }, 30_000)
  }
  if (reachable.value) syncNow().catch(() => undefined)
}

export function stopOffline() {
  currentUserId = ''
}
