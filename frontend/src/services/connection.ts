/**
 * Can this device reach Green Buffet right now, and if not, why (1.41.0)?
 *
 * Used by the sign-in page. It asks the health check (never a sign-in), at
 * once, then again after 3, 6, 12, 24 and every 30 seconds while something
 * is wrong, one check at a time, and at once when the phone says its network
 * is back or someone taps Retry. It only names a cause it has evidence for:
 *
 *   offline      the device itself says it has no network
 *   starting     the server answered "starting" (it was asleep and is waking),
 *                or a check was accepted but is taking long (typical of waking)
 *   waking       the address answered but the server behind it did not yet
 *                (a 502/504 from the relay)
 *   unavailable  the server answered that it cannot work (database down, or
 *                it could not finish starting)
 *   unreachable  nothing answered at all: the network, or something on the
 *                way, is not letting the request through
 *   ok           answered and ready
 *
 * Whatever this says, signing in is decided by the server: a page that
 * thinks it is connected cannot let anyone in.
 */
import { ref } from 'vue'
import { BASE } from './api'

export type ConnState = 'checking' | 'ok' | 'starting' | 'waking' | 'unavailable' | 'unreachable' | 'offline'

export const conn = ref<ConnState>('checking')
/** True while a check is on its way. */
export const checkingNow = ref(false)
export const lastChecked = ref<number | null>(null)

const GAPS = [3_000, 6_000, 12_000, 24_000, 30_000]
const CHECK_TIMEOUT_MS = 20_000
let attempt = 0
let timer: number | undefined
let busy = false
let again = false
let watching = false

async function once(): Promise<ConnState> {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return 'offline'
  const controller = new AbortController()
  const limit = window.setTimeout(() => controller.abort(), CHECK_TIMEOUT_MS)
  try {
    const r = await fetch(`${BASE}/health`, { cache: 'no-store', signal: controller.signal })
    if (r.ok) return 'ok'
    let status = ''
    try { status = String((await r.json()).status ?? '') } catch { /* not JSON */ }
    if (r.status === 503) return status === 'starting' ? 'starting' : 'unavailable'
    if (r.status === 502 || r.status === 504) return 'waking'
    return 'unavailable'
  } catch (e) {
    if ((e as { name?: string }).name === 'AbortError') return 'waking'
    return typeof navigator !== 'undefined' && navigator.onLine === false ? 'offline' : 'unreachable'
  } finally {
    window.clearTimeout(limit)
  }
}

function schedule() {
  window.clearTimeout(timer)
  if (!watching || conn.value === 'ok') return
  timer = window.setTimeout(() => void check(), GAPS[Math.min(attempt, GAPS.length - 1)])
  attempt += 1
}

export async function check(): Promise<ConnState> {
  if (busy) { again = true; return conn.value }
  busy = true
  checkingNow.value = true
  try {
    conn.value = await once()
    lastChecked.value = Date.now()
    if (conn.value === 'ok') attempt = 0
  } finally {
    busy = false
    checkingNow.value = false
  }
  // A Retry tapped while a check was already on its way asks again now,
  // so the answer reflects the moment of the tap.
  if (again) { again = false; return check() }
  schedule()
  return conn.value
}

/** Tap on "Retry connection": check now and restart the back-off. */
export function retryNow(): Promise<ConnState> {
  attempt = 0
  window.clearTimeout(timer)
  return check()
}

function onOnline() { void retryNow() }
function onOffline() { conn.value = 'offline'; schedule() }

export function watchConnection() {
  if (watching) return
  watching = true
  window.addEventListener('online', onOnline)
  window.addEventListener('offline', onOffline)
  void retryNow()
}

export function stopWatching() {
  watching = false
  window.clearTimeout(timer)
  window.removeEventListener('online', onOnline)
  window.removeEventListener('offline', onOffline)
}

/** The words for each state, for staff, without technical terms. */
export const CONN_TEXT: Record<ConnState, string> = {
  checking: 'Connecting to Green Buffet. Please wait.',
  ok: '',
  starting: 'The server is starting. This may take a moment.',
  waking: 'The server is not answering yet. It may be starting; trying again automatically.',
  unavailable: 'The system is temporarily unavailable. Please try again shortly.',
  unreachable: 'Unable to connect to Green Buffet. Check this device’s internet, then try again.',
  offline: 'This device has no internet connection.',
}
