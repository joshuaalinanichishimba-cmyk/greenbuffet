/**
 * This device's offline identity: its key, the offline passes of the people
 * who may sell on it, the PIN check, and its own record of events.
 *
 * Simple version:
 * - The first time, the device makes a key pair inside the browser. The
 *   private half cannot be read out of the browser, even by this code; the
 *   public half is sent to the server when the device is registered.
 * - Once an owner has approved the device, each cashier signed in online
 *   presses "Prepare for offline" and chooses a PIN. The server signs a pass
 *   for that person on this device for a limited time. The PIN stays here,
 *   stored only as a slow one-way hash.
 * - With the internet down, the cashier picks their name and types the PIN.
 *   The device checks the pass's signature, its expiry, that it is for this
 *   device, and the PIN. Then the till opens for cash sales only.
 * - Each offline sale is signed with the device's key, so the server can
 *   tell it came from this registered device under that pass.
 *
 * Limits, said plainly (also in OFFLINE-OPERATIONS-GUIDE.md):
 * - This is checked by the browser on the device. Someone who controls the
 *   device and its browser profile can get round the PIN attempt limits or
 *   copy the hash and guess short PINs away from it. It is not as strong as
 *   the server's own sign-in, which is why a pass only allows cash sales,
 *   lasts hours not days, and every sale is checked again on arrival.
 * - Time: a device whose clock is wound back could use an expired pass. The
 *   device remembers the latest time it has seen (including the server's
 *   time when the pass was issued) and refuses to unlock if the clock is
 *   earlier than that. That stops a careless or casual change, not a
 *   determined one, and the server still checks each sale's time against
 *   the pass.
 */
import { ref, toRaw } from 'vue'
import { ApiError, APP_VERSION, api } from './api'
import {
  lastSynced, onAfterSync, problemCount, store, useSaleSigner, waiting, waitingCount, waitingNgwee,
  type OfflineSale,
} from './offline'

export interface PassPayload {
  v: number
  gid: string
  did: string
  uid: string
  name: string
  role: string
  scope: string[]
  iat: number
  exp: number
  pv: number
}

interface StoredPass {
  user_id: string
  name: string
  role: string
  pass: string
  payload: PassPayload
  salt: string
  verifier: string
  iterations: number
  failures: number
  next_try_at: number
  locked: boolean
  prepared_at: string
}

export interface DeviceInfo {
  id: string
  name: string
  status: 'waiting' | 'approved' | 'revoked'
  key_print: string
  revoke_reason?: string
  checked_at?: string
}

export interface PassSummary {
  user_id: string
  name: string
  role: string
  expires_at: string
  state: 'ready' | 'expired' | 'locked'
}

const PIN_ITERATIONS = 310_000
const CLOCK_SLACK_MS = 5 * 60_000
// Wrong PINs: the first three are free, then a growing wait, then the pass
// is locked until the person signs in online again.
const FREE_TRIES = 3
const LOCK_AFTER = 6

export const device = ref<DeviceInfo | null>(null)
export const passes = ref<PassSummary[]>([])
export const storageNote = ref('')
export const persisted = ref<boolean | null>(null)

const enc = new TextEncoder()

function b64(bytes: ArrayBuffer | Uint8Array): string {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes)
  let text = ''
  arr.forEach((b) => (text += String.fromCharCode(b)))
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function unb64(text: string): Uint8Array {
  const plain = atob(text.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((text.length + 3) % 4))
  return Uint8Array.from(plain, (c) => c.charCodeAt(0))
}

/** True when this browser can do what offline sign-in needs. */
export function supported(): boolean {
  return typeof window !== 'undefined' && !!window.crypto?.subtle && !!window.indexedDB && window.isSecureContext
}

// ---- the device's key --------------------------------------------------------

async function keyPair(): Promise<CryptoKeyPair> {
  const existing = await store.get<CryptoKeyPair>('device', 'keypair')
  if (existing) return existing
  // extractable: false. The browser will sign with the private key but never
  // hand it over, so copying this page's data elsewhere does not copy the key.
  const pair = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign', 'verify'])
  await store.put('device', pair, 'keypair')
  return pair
}

async function signWithDevice(message: string): Promise<string> {
  const pair = await keyPair()
  const sig = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, pair.privateKey, enc.encode(message))
  return b64(sig)
}

export async function loadDevice(): Promise<DeviceInfo | null> {
  try {
    device.value = (await store.get<DeviceInfo>('device', 'info')) ?? null
    await refreshPasses()
  } catch {
    device.value = null
  }
  return device.value
}

export async function registerDevice(name: string): Promise<DeviceInfo> {
  const pair = await keyPair()
  const jwk = await crypto.subtle.exportKey('jwk', pair.publicKey)
  const out = await api.post<DeviceInfo>('/offline/devices', {
    name, public_key: { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y },
  })
  const info: DeviceInfo = { id: out.id, name: out.name, status: out.status, key_print: out.key_print,
    checked_at: new Date().toISOString() }
  await store.put('device', info, 'info')
  device.value = info
  await logEvent('device_registered', `${info.name}, ${info.status}`)
  await askToKeepStorage()
  return info
}

// ---- the server's key, the clock ---------------------------------------------

async function serverKey(): Promise<CryptoKey | null> {
  const jwk = await store.get<JsonWebKey>('device', 'server-key')
  if (!jwk) return null
  return crypto.subtle.importKey('jwk', jwk, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])
}

async function fetchServerKey(): Promise<void> {
  const r = await api.get<{ jwk: JsonWebKey }>('/offline/key')
  await store.put('device', r.jwk, 'server-key')
}

async function lastSeen(): Promise<number> {
  return (await store.get<number>('device', 'last-seen')) ?? 0
}

async function sawTime(ms: number): Promise<void> {
  if (ms > (await lastSeen())) await store.put('device', ms, 'last-seen')
}

async function readPass(token: string): Promise<PassPayload | null> {
  const key = await serverKey()
  if (!key) return null
  const [body, sig] = token.split('.')
  if (!body || !sig) return null
  const bytes = unb64(body)
  const ok = await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, unb64(sig), bytes)
  return ok ? (JSON.parse(new TextDecoder().decode(bytes)) as PassPayload) : null
}

// ---- PIN ---------------------------------------------------------------------

async function pinHash(pin: string, salt: Uint8Array, iterations: number): Promise<string> {
  const base = await crypto.subtle.importKey('raw', enc.encode(pin), 'PBKDF2', false, ['deriveBits'])
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations }, base, 256)
  return b64(bits)
}

function sameText(a: string, b: string): boolean {
  if (a.length !== b.length) return false
  let diff = 0
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i)
  return diff === 0
}

/** A PIN the device accepts: 6 to 12 digits, not all the same, not a run. */
export function pinProblem(pin: string): string {
  if (!/^\d{6,12}$/.test(pin)) return 'Use 6 to 12 digits.'
  if (/^(\d)\1+$/.test(pin)) return 'Not the same digit over and over.'
  if ('01234567890123456789'.includes(pin) || '98765432109876543210'.includes(pin)) return 'Not a run like 123456.'
  return ''
}

// ---- passes ------------------------------------------------------------------

async function allPasses(): Promise<StoredPass[]> {
  try {
    return await store.all<StoredPass>('passes')
  } catch {
    return []
  }
}

async function refreshPasses(): Promise<void> {
  const now = Date.now()
  passes.value = (await allPasses()).map((p) => ({
    user_id: p.user_id, name: p.name, role: p.role, expires_at: new Date(p.payload.exp * 1000).toISOString(),
    state: p.locked ? 'locked' : p.payload.exp * 1000 <= now ? 'expired' : 'ready',
  }))
}

export async function myPass(userId: string): Promise<PassSummary | null> {
  await refreshPasses()
  return passes.value.find((p) => p.user_id === userId) ?? null
}

/** Signed in online: gets a fresh pass for this person on this device. */
export async function prepareOffline(userId: string, pin: string): Promise<PassSummary> {
  const problem = pinProblem(pin)
  if (problem) throw new Error(problem)
  if (!device.value) throw new Error('Register this device first.')
  await fetchServerKey()
  const { challenge } = await api.get<{ challenge: string }>(`/offline/devices/${device.value.id}/challenge`)
  const signature = await signWithDevice(`gb-offline-pass|${device.value.id}|${userId}|${challenge}`)
  const out = await api.post<{ pass: string; payload: PassPayload; server_time: string }>(
    `/offline/devices/${device.value.id}/pass`, { challenge, signature })
  const checked = await readPass(out.pass)
  if (!checked || checked.uid !== userId || checked.did !== device.value.id) {
    throw new Error('The pass the server sent could not be checked on this device. Try again.')
  }
  const salt = crypto.getRandomValues(new Uint8Array(16))
  const stored: StoredPass = {
    user_id: userId, name: checked.name, role: checked.role, pass: out.pass, payload: checked,
    salt: b64(salt), verifier: await pinHash(pin, salt, PIN_ITERATIONS), iterations: PIN_ITERATIONS,
    failures: 0, next_try_at: 0, locked: false, prepared_at: new Date().toISOString(),
  }
  await store.put('passes', stored)
  await sawTime(Math.max(Date.parse(out.server_time), Date.now()))
  if (device.value.status !== 'approved') {
    const next: DeviceInfo = { ...toRaw(device.value), status: 'approved' }
    await store.put('device', next, 'info')
    device.value = next
  }
  await logEvent('pass_prepared', `Until ${new Date(checked.exp * 1000).toISOString()}`, checked.uid, checked.name)
  await askToKeepStorage()
  await refreshPasses()
  return passes.value.find((p) => p.user_id === userId)!
}

/** Removes this person's pass from the device (their choice, or revoked). */
export async function forgetPass(userId: string, why = 'removed'): Promise<void> {
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (!p) return
  await store.remove('passes', userId)
  await logEvent('pass_removed', why, p.user_id, p.name)
  await refreshPasses()
}

export type UnlockResult =
  | { ok: true; payload: PassPayload }
  | { ok: false; reason: string; wait_seconds?: number }

/** The offline sign-in. Everything here runs on the device, without the server. */
export async function unlockOffline(userId: string, pin: string): Promise<UnlockResult> {
  if (!supported()) return { ok: false, reason: 'This browser cannot do offline sign-in.' }
  const info = device.value ?? (await loadDevice())
  if (!info) return { ok: false, reason: 'This device has not been registered for offline access.' }
  if (info.status === 'revoked') return { ok: false, reason: 'This device was revoked by an owner.' }
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (!p) return { ok: false, reason: 'Offline access is not prepared for you on this device.' }
  if (p.locked) {
    return { ok: false, reason: 'Too many wrong PINs. Offline sign-in is locked for you on this device until you sign in online.' }
  }
  const now = Date.now()
  if (p.next_try_at > now) {
    return { ok: false, reason: 'Wait before trying again.', wait_seconds: Math.ceil((p.next_try_at - now) / 1000) }
  }
  if (now + CLOCK_SLACK_MS < (await lastSeen())) {
    await logEvent('clock_back', 'Device clock earlier than its last use', p.user_id, p.name)
    return { ok: false, reason: "This device's clock is earlier than the last time it was used. Correct the date and time." }
  }
  const payload = await readPass(p.pass)
  if (!payload || payload.uid !== p.user_id || payload.did !== info.id || !payload.scope.includes('cash_sale')) {
    await logEvent('pass_bad', 'Offline pass failed its check', p.user_id, p.name)
    return { ok: false, reason: 'The offline pass on this device is not valid. Sign in online to get a new one.' }
  }
  if (payload.exp * 1000 <= now) {
    return { ok: false, reason: 'Your offline access has expired. Online verification is required.' }
  }
  const given = await pinHash(pin, unb64(p.salt), p.iterations)
  if (!sameText(given, p.verifier)) {
    const failures = p.failures + 1
    const locked = failures >= LOCK_AFTER
    const wait = failures <= FREE_TRIES ? 0 : 30 * 2 ** (failures - FREE_TRIES - 1)
    await store.put('passes', { ...p, failures, locked, next_try_at: locked ? 0 : now + wait * 1000 })
    await logEvent(locked ? 'pin_locked' : 'pin_failed', `Wrong PIN (${failures})`, p.user_id, p.name)
    await refreshPasses()
    return locked
      ? { ok: false, reason: 'Too many wrong PINs. Offline sign-in is now locked for you on this device until you sign in online.' }
      : { ok: false, reason: wait ? `Wrong PIN. Wait ${wait} seconds before the next try.` : 'Wrong PIN.', wait_seconds: wait || undefined }
  }
  await store.put('passes', { ...p, failures: 0, next_try_at: 0 })
  await sawTime(now)
  await logEvent('unlock', 'Offline sign-in', p.user_id, p.name)
  return { ok: true, payload }
}

/** A successful online sign-in clears that person's wrong-PIN lock. */
export async function clearPinLock(userId: string): Promise<void> {
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (p && (p.locked || p.failures)) await store.put('passes', { ...p, locked: false, failures: 0, next_try_at: 0 })
  await refreshPasses()
}

// ---- signing sales -------------------------------------------------------------

/** The device's signature over a sale, under the taker's pass if they have one. */
async function signSale(sale: OfflineSale): Promise<Partial<OfflineSale>> {
  const info = device.value ?? (await loadDevice())
  if (!info || info.status === 'revoked') return {}
  const p = (await allPasses()).find((x) => x.user_id === sale.user_id)
  if (!p || p.locked || p.payload.exp * 1000 <= Date.now()) return {}
  await sawTime(Date.parse(sale.taken_at))
  const stamp = new Date(sale.taken_at).toISOString().slice(0, 19)
  const signature = await signWithDevice(`gb-offline-sale|${sale.id}|${sale.charged_ngwee}|${stamp}`)
  await logEvent('sale', `${sale.receipt_number}, ${sale.charged_ngwee} ngwee`, sale.user_id, sale.user_name)
  return { device_id: info.id, grant_id: p.payload.gid, signature }
}
useSaleSigner(signSale)

// ---- the device's own record ---------------------------------------------------

interface LocalEvent {
  id: string
  at: string
  kind: string
  detail: string
  user_id: string
  user_name: string
  sent: boolean
}

export async function logEvent(kind: string, detail = '', userId = '', userName = ''): Promise<void> {
  try {
    await store.put('events', { id: crypto.randomUUID(), at: new Date().toISOString(), kind, detail: detail.slice(0, 300),
      user_id: userId, user_name: userName, sent: false } satisfies LocalEvent)
  } catch {
    /* storage blocked: nothing to keep it in */
  }
}

export async function unsentEvents(): Promise<number> {
  try {
    return (await store.all<LocalEvent>('events')).filter((e) => !e.sent).length
  } catch {
    return 0
  }
}

async function sendEvents(): Promise<void> {
  if (!device.value) return
  const all = await store.all<LocalEvent>('events')
  const unsent = all.filter((e) => !e.sent).slice(0, 400)
  if (unsent.length) {
    await api.post(`/offline/devices/${device.value.id}/events`, {
      events: unsent.map(({ id, at, kind, detail, user_id, user_name }) => ({ id, at, kind, detail, user_id, user_name })),
    })
    for (const e of unsent) await store.put('events', { ...e, sent: true })
  }
  // Sent events are kept for a while for the device page, then trimmed;
  // the server keeps them for good.
  const sent = all.filter((e) => e.sent).sort((a, b) => b.at.localeCompare(a.at))
  for (const e of sent.slice(300)) await store.remove('events', e.id)
}

export async function recentEvents(limit = 40): Promise<LocalEvent[]> {
  try {
    return (await store.all<LocalEvent>('events')).sort((a, b) => b.at.localeCompare(a.at)).slice(0, limit)
  } catch {
    return []
  }
}

// ---- reporting in ---------------------------------------------------------------

/**
 * Tells the server what this device holds and asks whether the device and
 * this person's pass are still good. A revoked device loses every pass at
 * once; a revoked or expired pass is removed. Sales are never removed here.
 */
export async function reportIn(userId: string, synced = false): Promise<void> {
  const info = device.value ?? (await loadDevice())
  if (!info) return
  const mine = (await allPasses()).find((p) => p.user_id === userId)
  try {
    const r = await api.post<{ device: string; revoke_reason: string; pass: string; server_time: string }>(
      `/offline/devices/${info.id}/report`, {
        waiting: waitingCount.value, waiting_ngwee: waitingNgwee.value, problems: problemCount.value,
        app_version: APP_VERSION, synced, grant_id: mine?.payload.gid ?? '',
      })
    await sawTime(Date.parse(r.server_time))
    if (r.device === 'unknown') {
      await store.remove('device', 'info')
      device.value = null
    } else {
      // A plain object: IndexedDB cannot store Vue's reactive wrapper.
      const next: DeviceInfo = { ...toRaw(info), status: r.device as DeviceInfo['status'],
        revoke_reason: r.revoke_reason, checked_at: new Date().toISOString() }
      await store.put('device', next, 'info')
      device.value = next
    }
    if (r.device === 'revoked') {
      for (const p of await allPasses()) await forgetPass(p.user_id, 'device revoked')
      await logEvent('device_revoked', r.revoke_reason)
    } else if (mine && ['revoked', 'expired', 'unknown'].includes(r.pass)) {
      await forgetPass(userId, `pass ${r.pass}`)
    } else if (mine) {
      await clearPinLock(userId)
    }
    await sendEvents()
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
  }
}

let reportingFor = ''
/** Reports after every send while this person is signed in online. */
export function reportAfterSync(userId: string) {
  reportingFor = userId
}
onAfterSync((ok) => {
  if (reportingFor) reportIn(reportingFor, ok).catch(() => undefined)
})

// ---- keeping the storage ------------------------------------------------------------

/** Asks the browser not to clear this site's storage when space runs low,
 * and notes how much room is left. */
export async function askToKeepStorage(): Promise<void> {
  try {
    if (navigator.storage?.persist) persisted.value = (await navigator.storage.persisted()) || (await navigator.storage.persist())
    if (navigator.storage?.estimate) {
      const { usage = 0, quota = 0 } = await navigator.storage.estimate()
      const free = quota - usage
      storageNote.value = quota && free < 50 * 1024 * 1024
        ? 'This device is almost out of storage for the till. Sales waiting to send are at risk: connect and send them, then free some space.'
        : ''
    }
  } catch {
    /* not available in this browser */
  }
}

export async function storageFigures(): Promise<{ usage: number; quota: number } | null> {
  try {
    const { usage = 0, quota = 0 } = await navigator.storage.estimate()
    return { usage, quota }
  } catch {
    return null
  }
}

export { lastSynced, waiting }
