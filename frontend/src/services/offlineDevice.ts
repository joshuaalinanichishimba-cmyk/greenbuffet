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
import { updateReady, workerState, workerVersion } from './appUpdate'
import { install } from './install'
import {
  DB_VERSION, keep, kept, lastSyncError, lastSynced, onAfterSync, onOutage, problemCount, store, useSaleSigner, waiting, waitingCount, waitingNgwee,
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
  // Fingerprint or face unlock, when the person set it up on this device.
  biometric?: Biometric
}

interface Biometric {
  credential_id: string
  public_key: string // SubjectPublicKeyInfo, base64url
  algorithm: number // COSE: -7 is ES256, -257 is RS256
  added_at: string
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
  biometric: boolean
  scope: string[]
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

/**
 * Quick Staff Login (1.40.0): proves to the server that this browser is the
 * approved till, by signing a fresh one-time challenge with the till's own
 * key (which never leaves the browser). Returns what the PIN sign-in sends.
 */
export async function proveTill(): Promise<{ device_id: string; challenge: string; signature: string } | null> {
  const info = device.value ?? (await loadDevice())
  if (!info) return null
  const { challenge } = await api.post<{ challenge: string }>('/auth/till/challenge', { device_id: info.id })
  const signature = await signWithDevice(`gb-till|${info.id}|${challenge}`)
  return { device_id: info.id, challenge, signature }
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
    biometric: !!p.biometric,
    scope: p.payload.scope,
  }))
}

export async function myPass(userId: string): Promise<PassSummary | null> {
  await refreshPasses()
  return passes.value.find((p) => p.user_id === userId) ?? null
}

/** Asks the server for a signed pass for this person on this device. */
async function fetchPass(userId: string): Promise<{ pass: string; checked: PassPayload; server_time: string }> {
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
  return { pass: out.pass, checked, server_time: out.server_time }
}

async function keepPass(stored: StoredPass, serverTime: string, event: string): Promise<PassSummary> {
  await store.put('passes', stored)
  await sawTime(Math.max(Date.parse(serverTime), Date.now()))
  if (device.value && device.value.status !== 'approved') {
    const next: DeviceInfo = { ...toRaw(device.value), status: 'approved' }
    await store.put('device', next, 'info')
    device.value = next
  }
  await logEvent(event, `Until ${new Date(stored.payload.exp * 1000).toISOString()}`, stored.user_id, stored.name)
  await askToKeepStorage()
  await refreshPasses()
  return passes.value.find((p) => p.user_id === stored.user_id)!
}

/** Signed in online: gets a fresh pass for this person on this device. */
export async function prepareOffline(userId: string, pin: string): Promise<PassSummary> {
  const problem = pinProblem(pin)
  if (problem) throw new Error(problem)
  const { pass, checked, server_time } = await fetchPass(userId)
  const salt = crypto.getRandomValues(new Uint8Array(16))
  const before = (await allPasses()).find((x) => x.user_id === userId)
  return keepPass({
    user_id: userId, name: checked.name, role: checked.role, pass, payload: checked,
    salt: b64(salt), verifier: await pinHash(pin, salt, PIN_ITERATIONS), iterations: PIN_ITERATIONS,
    failures: 0, next_try_at: 0, locked: false, prepared_at: new Date().toISOString(),
    biometric: before?.biometric,
  }, server_time, 'pass_prepared')
}

/** Whether this person has chosen an offline PIN on this device before. */
export async function hasOfflinePin(userId: string): Promise<boolean> {
  const p = (await allPasses()).find((x) => x.user_id === userId)
  return !!(p && p.verifier && !p.locked)
}

/**
 * Renews this person's pass without asking for the PIN again (1.42.0): the
 * PIN they chose before stays (only its slow hash is kept here); the server
 * signs a fresh pass for another shift. A locked pass (too many wrong PINs)
 * is never renewed this way: the PIN must be chosen again.
 */
export async function renewOffline(userId: string): Promise<PassSummary> {
  const before = (await allPasses()).find((x) => x.user_id === userId)
  if (!before || !before.verifier || before.locked) throw new Error('Choose an offline PIN first.')
  const { pass, checked, server_time } = await fetchPass(userId)
  return keepPass({ ...before, name: checked.name, role: checked.role, pass, payload: checked,
    failures: 0, next_try_at: 0, prepared_at: new Date().toISOString() }, server_time, 'pass_renewed')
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
/** The offline sign-in. Everything here runs on the device, without the
 * server: the pass is checked the same way whether the person proves who
 * they are with their PIN or with the fingerprint or face set up here. */
export async function unlockOffline(userId: string, pin: string): Promise<UnlockResult> {
  return unlock(userId, { pin })
}

export async function unlockWithBiometric(userId: string): Promise<UnlockResult> {
  return unlock(userId, { biometric: true })
}

async function unlock(userId: string, how: { pin?: string; biometric?: boolean }): Promise<UnlockResult> {
  if (!supported()) return { ok: false, reason: 'This browser cannot do offline sign-in.' }
  const info = device.value ?? (await loadDevice())
  if (!info) return { ok: false, reason: 'This device has not been registered for offline access.' }
  if (info.status === 'revoked') return { ok: false, reason: 'This device was revoked by an owner.' }
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (!p) return { ok: false, reason: 'Offline access is not prepared for you on this device.' }
  if (p.locked) {
    return { ok: false, reason: 'Too many failed tries. Offline sign-in is locked for you on this device until you sign in online.' }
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
  let proved = false
  let what = 'PIN'
  if (how.biometric) {
    what = 'fingerprint or face'
    if (!p.biometric) return { ok: false, reason: 'Fingerprint or face unlock is not set up for you on this device.' }
    try {
      proved = await checkBiometric(p.biometric)
    } catch {
      // Cancelled, timed out or not recognised: not a wrong guess, so it is
      // not counted, and the PIN still works.
      return { ok: false, reason: 'The fingerprint or face check did not finish. Try again, or use your PIN.' }
    }
  } else {
    proved = sameText(await pinHash(how.pin ?? '', unb64(p.salt), p.iterations), p.verifier)
  }
  if (!proved) {
    const failures = p.failures + 1
    const locked = failures >= LOCK_AFTER
    const wait = failures <= FREE_TRIES ? 0 : 30 * 2 ** (failures - FREE_TRIES - 1)
    await store.put('passes', { ...p, failures, locked, next_try_at: locked ? 0 : now + wait * 1000 })
    await logEvent(locked ? 'pin_locked' : 'pin_failed', `Wrong ${what} (${failures})`, p.user_id, p.name)
    await refreshPasses()
    return locked
      ? { ok: false, reason: 'Too many failed tries. Offline sign-in is now locked for you on this device until you sign in online.' }
      : { ok: false, reason: wait ? `Wrong ${what}. Wait ${wait} seconds before the next try.` : `Wrong ${what}.`,
          wait_seconds: wait || undefined }
  }
  await store.put('passes', { ...p, failures: 0, next_try_at: 0 })
  await sawTime(now)
  await logEvent('unlock', how.biometric ? 'Offline sign-in (fingerprint or face)' : 'Offline sign-in (PIN)', p.user_id, p.name)
  return { ok: true, payload }
}

// ---- fingerprint or face ---------------------------------------------------------
//
// Uses the device's own screen lock (Windows Hello, Touch ID, Android's
// fingerprint or face unlock) through WebAuthn. The fingerprint or face never
// leaves the device or reaches this app: the device's security chip signs a
// fresh random challenge, and this code checks that signature with the
// public key kept when it was set up, and that the device says the person
// was verified (not just present). It needs the offline pass all the same,
// and the PIN keeps working beside it.

export async function biometricAvailable(): Promise<boolean> {
  try {
    return !!window.PublicKeyCredential
      && await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()
  } catch {
    return false
  }
}

/** Signed in online, with a pass on this device: sets up fingerprint or face. */
export async function addBiometric(userId: string, userName: string): Promise<void> {
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (!p) throw new Error('Prepare offline access with a PIN first.')
  const cred = await navigator.credentials.create({
    publicKey: {
      challenge: crypto.getRandomValues(new Uint8Array(32)),
      rp: { name: 'The Green Buffet', id: window.location.hostname },
      user: { id: enc.encode(`gb-offline-${userId}`), name: userName, displayName: userName },
      pubKeyCredParams: [{ type: 'public-key', alg: -7 }, { type: 'public-key', alg: -257 }],
      authenticatorSelection: { authenticatorAttachment: 'platform', userVerification: 'required',
        residentKey: 'discouraged' },
      timeout: 60_000,
      attestation: 'none',
    },
  }) as PublicKeyCredential | null
  if (!cred) throw new Error('Fingerprint or face was not set up.')
  const response = cred.response as AuthenticatorAttestationResponse
  const spki = response.getPublicKey?.()
  const algorithm = response.getPublicKeyAlgorithm?.()
  if (!spki || (algorithm !== -7 && algorithm !== -257)) {
    throw new Error('This browser cannot set up fingerprint or face unlock for offline use. Keep using the PIN.')
  }
  await store.put('passes', { ...p, biometric: { credential_id: b64(cred.rawId), public_key: b64(spki), algorithm,
    added_at: new Date().toISOString() } })
  await logEvent('biometric_added', 'Fingerprint or face unlock set up', p.user_id, p.name)
  await refreshPasses()
}

export async function removeBiometric(userId: string): Promise<void> {
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (!p?.biometric) return
  await store.put('passes', { ...p, biometric: undefined })
  await logEvent('biometric_removed', 'Fingerprint or face unlock removed', p.user_id, p.name)
  await refreshPasses()
}

async function checkBiometric(b: Biometric): Promise<boolean> {
  const challenge = crypto.getRandomValues(new Uint8Array(32))
  const got = await navigator.credentials.get({
    publicKey: { challenge, allowCredentials: [{ type: 'public-key', id: unb64(b.credential_id) }],
      userVerification: 'required', rpId: window.location.hostname, timeout: 60_000 },
  }) as PublicKeyCredential | null
  if (!got) throw new Error('cancelled')
  const r = got.response as AuthenticatorAssertionResponse
  const client = JSON.parse(new TextDecoder().decode(r.clientDataJSON)) as { type: string; challenge: string; origin: string }
  if (client.type !== 'webauthn.get' || client.challenge !== b64(challenge) || client.origin !== window.location.origin) {
    return false
  }
  const data = new Uint8Array(r.authenticatorData)
  const rpHash = new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(window.location.hostname)))
  if (!rpHash.every((v, i) => v === data[i])) return false
  const flags = data[32]
  if (!(flags & 0x01) || !(flags & 0x04)) return false // present and verified
  const signed = new Uint8Array(data.length + 32)
  signed.set(data, 0)
  signed.set(new Uint8Array(await crypto.subtle.digest('SHA-256', r.clientDataJSON)), data.length)
  if (b.algorithm === -7) {
    const key = await crypto.subtle.importKey('spki', unb64(b.public_key), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify'])
    return crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, derToRaw(new Uint8Array(r.signature)), signed)
  }
  const key = await crypto.subtle.importKey('spki', unb64(b.public_key), { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' },
    false, ['verify'])
  return crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, r.signature, signed)
}

/** WebAuthn gives ECDSA signatures in DER; WebCrypto wants r||s. */
function derToRaw(der: Uint8Array): Uint8Array {
  let i = 2
  if (der[1] & 0x80) i += der[1] & 0x7f
  const part = () => {
    i += 1 // INTEGER tag
    const len = der[i]
    i += 1
    let v = der.slice(i, i + len)
    i += len
    while (v.length > 32 && v[0] === 0) v = v.slice(1)
    const out = new Uint8Array(32)
    out.set(v, 32 - v.length)
    return out
  }
  const r = part()
  const s2 = part()
  const raw = new Uint8Array(64)
  raw.set(r, 0)
  raw.set(s2, 32)
  return raw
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

// Outages are only recorded on a registered device: the server keeps them
// against the device, and an unregistered one has nowhere to send them.
onOutage(async (startedAt, seconds) => {
  const info = device.value ?? (await loadDevice())
  if (!info) return
  const minutes = Math.round(seconds / 6) / 10
  await logEvent('outage', `Server out of reach for ${minutes} min`, '', '', startedAt, Math.min(seconds, 7 * 86400))
})

// ---- the device's own record ---------------------------------------------------

interface LocalEvent {
  id: string
  at: string
  kind: string
  detail: string
  user_id: string
  user_name: string
  sent: boolean
  seconds?: number
}

export async function logEvent(kind: string, detail = '', userId = '', userName = '', at?: string,
  seconds?: number): Promise<void> {
  try {
    await store.put('events', { id: crypto.randomUUID(), at: at ?? new Date().toISOString(), kind,
      detail: detail.slice(0, 300), user_id: userId, user_name: userName, sent: false, seconds } satisfies LocalEvent)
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
      events: unsent.map(({ id, at, kind, detail, user_id, user_name, seconds }) =>
        ({ id, at, kind, detail, user_id, user_name, seconds: seconds ?? 0 })),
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
        app_version: APP_VERSION, synced, grant_id: mine?.payload.gid ?? '', diagnostics: await diagnostics(),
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
  if (ok && reportingFor) sendOfflineClocks(reportingFor).catch(() => undefined)
})

// ---- clocking while the server cannot be reached (1.45.0) -------------------------
//
// Only on an approved till, under the person's own offline pass, signed with
// the till's key. Kept here until the server answers; the server changes
// attendance only if the signature, pass and times check out, and otherwise
// keeps the clocking for an owner to look at.

export interface OfflineClock {
  id: string; user_id: string; user_name: string; kind: 'in' | 'out'; at: string
  device_id: string; grant_id: string; signature: string
  state: 'waiting' | 'sent' | 'review'; note: string
}
export const offlineClocks = ref<OfflineClock[]>([])

async function loadClocks(): Promise<OfflineClock[]> {
  offlineClocks.value = (await kept<OfflineClock[]>('clock-queue')) ?? []
  return offlineClocks.value
}

/** Clock in or out with no server. Refused, with a reason, when this till is
 * not approved or the person has no usable offline pass. */
export async function clockOffline(userId: string, userName: string, kind: 'in' | 'out'): Promise<OfflineClock> {
  const info = device.value ?? (await loadDevice())
  if (!info || info.status !== 'approved') throw new Error('Clocking offline needs a till the owners have approved.')
  const p = (await allPasses()).find((x) => x.user_id === userId)
  if (!p || p.locked || p.payload.exp * 1000 <= Date.now()) {
    throw new Error('You need a current offline pass on this till. Use Request a correction when the server is back.')
  }
  const list = await loadClocks()
  const last = [...list].reverse().find((c) => c.user_id === userId)
  if (last && last.kind === kind && last.state === 'waiting') {
    throw new Error(kind === 'in' ? 'Already clocked in on this till.' : 'Already clocked out on this till.')
  }
  const at = new Date()
  await sawTime(at.getTime())
  const id = crypto.randomUUID()
  const stamp = at.toISOString().slice(0, 19)
  const signature = await signWithDevice(`gb-offline-clock|${id}|${kind}|${stamp}`)
  const entry: OfflineClock = { id, user_id: userId, user_name: userName, kind, at: stamp + 'Z',
    device_id: info.id, grant_id: p.payload.gid, signature, state: 'waiting', note: '' }
  await keep('clock-queue', [...list, entry].slice(-200))
  await logEvent('clock', kind, userId, userName)
  await loadClocks()
  return entry
}

/** This person's clockings still on the till, sent now. */
export async function sendOfflineClocks(userId: string): Promise<number> {
  const list = await loadClocks()
  let sent = 0
  for (const c of list) {
    if (c.user_id !== userId || c.state !== 'waiting') continue
    try {
      const r = await api.post<{ status: string; note: string }>('/people/offline-clock', {
        id: c.id, kind: c.kind, at: c.at, device_id: c.device_id, grant_id: c.grant_id, signature: c.signature })
      c.state = r.status === 'applied' ? 'sent' : 'review'
      c.note = r.note
      sent += 1
    } catch (e) {
      if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 401) {
        c.state = 'review'
        c.note = e.message
      } else break
    }
  }
  await keep('clock-queue', list)
  await loadClocks()
  return sent
}
loadClocks().catch(() => undefined)

// ---- what the device tells IT about itself -----------------------------------------

/** Plain facts about this device for the IT view of every till. No names,
 * customers, tokens, PINs or keys: the server also keeps only known fields. */
export async function diagnostics(): Promise<Record<string, unknown>> {
  const figures = await storageFigures()
  return {
    worker: workerState.value, worker_cache: await workerVersion(), update_waiting: updateReady.value,
    installed: install.installed.value, secure: window.isSecureContext, db_version: DB_VERSION,
    storage_used_mb: figures ? Math.round(figures.usage / 104857.6) / 10 : null,
    storage_quota_mb: figures ? Math.round(figures.quota / 1048576) : null,
    persisted: persisted.value, unsent_events: await unsentEvents(),
    last_sync_error: lastSyncError.value, browser: navigator.userAgent.slice(0, 120),
    screen: `${window.screen.width}x${window.screen.height}`, online_flag: navigator.onLine,
  }
}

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
