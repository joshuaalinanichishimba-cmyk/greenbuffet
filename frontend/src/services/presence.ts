/**
 * The heartbeat: how the team directory knows who is really connected.
 *
 * Every 30 seconds an open screen tells the server two things: it is still
 * there, and whether anyone has touched it since last time. Nothing about
 * what was typed, clicked or shown is sent. As the page closes it says so.
 *
 * When the heartbeat fails (network down, load shedding), the screen shows
 * a "reconnecting" strip and keeps trying; work on screen is not thrown away.
 *
 * It also runs the inactivity lock for shared counter computers: after the
 * minutes set in Settings with nobody touching the screen, it locks. The
 * kitchen display never locks itself: it is a board people read, not touch.
 */
import { ref } from 'vue'
import { api, getToken, authHeaders } from './api'
import { session } from '../stores/session'

/**
 * 1.49.0, management accounts only (owner, manager, accountant, analyst, IT):
 * after the owners' idle time the screen locks instead of signing out, with a
 * warning a minute before. The server enforces the same lock; this only shows
 * it on time. Cashier and kitchen screens keep their own rules (0 = no warning).
 */
export const lockWarning = ref(0)
let warningSeconds = 0
let checkTimer: number | undefined

// Open tabs of the app on this browser agree: one locks, all lock; one is
// unlocked or signed out, all are; activity in one keeps the others open.
type AuthMessage = { type: 'lock' | 'unlock' | 'signout' | 'touch' }
let channel: BroadcastChannel | null = null
try {
  channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('gb-auth') : null
} catch {
  channel = null
}
export function announce(type: AuthMessage['type']) {
  try { channel?.postMessage({ type }) } catch { /* closed */ }
}
let lastShared = 0
channel?.addEventListener('message', (e: MessageEvent<AuthMessage>) => {
  const type = e.data?.type
  if (type === 'touch') {
    lastTouch = Date.now()
    lockWarning.value = 0
  } else if (type === 'lock') {
    lockWarning.value = 0
    session.locked.value = true
  } else if (type === 'unlock') {
    lastTouch = Date.now()
    session.locked.value = false
  } else if (type === 'signout') {
    window.dispatchEvent(new CustomEvent('gb-session-ended'))
  }
})

const BEAT_MS = 30_000
let timer: number | undefined
let touched = true
let lastTouch = Date.now()
let lockMinutes = 10
let currentPath = () => window.location.pathname

function onTouch() {
  touched = true
  lastTouch = Date.now()
  if (lockWarning.value) lockWarning.value = 0
  if (lastTouch - lastShared > 15_000) {
    lastShared = lastTouch
    announce('touch')
  }
}

/** "Continue working" on the warning. */
export function keepWorking() {
  onTouch()
  touched = true
  void beat()
}

const EVENTS = ['pointerdown', 'keydown', 'touchstart', 'wheel'] as const

let beating = false
let firstBeat: number | undefined

async function beat() {
  if (!getToken() || !session.signedIn.value) return
  // Never two at once: a slow answer on a waking server is not a reason to
  // send another (production saw six in one second, 1.48.0).
  if (beating) return
  beating = true
  const active = touched
  touched = false
  try {
    const result = await api.post<{ tracked: boolean; locked: boolean; unread: number; lock_minutes: number;
      lock_warning_seconds?: number }>(
      '/presence/heartbeat', { active },
    )
    session.connected.value = true
    session.unread.value = result.unread
    lockMinutes = result.lock_minutes
    warningSeconds = result.lock_warning_seconds ?? 0
    if (result.locked) session.locked.value = true
  } catch (e) {
    const status = (e as { status?: number }).status
    // 0 = the server could not be reached at all.
    session.connected.value = status !== 0
    touched = touched || active
  } finally {
    beating = false
  }
  maybeLock()
}

function maybeLock() {
  if (session.locked.value || !lockMinutes || !session.signedIn.value) {
    lockWarning.value = 0
    return
  }
  const path = currentPath()
  if (path.startsWith('/kitchen') || path.startsWith('/login') || path.startsWith('/change-password')) return
  const idle = Date.now() - lastTouch
  const limit = lockMinutes * 60_000
  if (idle >= limit) {
    void lockNow()
    return
  }
  if (warningSeconds && idle >= limit - warningSeconds * 1000) {
    lockWarning.value = Math.max(1, Math.ceil((limit - idle) / 1000))
  } else if (lockWarning.value) {
    lockWarning.value = 0
  }
}

export async function lockNow() {
  lockWarning.value = 0
  session.locked.value = true
  announce('lock')
  try {
    await api.post('/auth/lock')
  } catch {
    /* offline: the screen is covered anyway, and unlocking needs the server */
  }
}

function onHide() {
  if (!getToken()) return
  const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
  // keepalive lets the request finish after the page has gone.
  fetch(`${base}/presence/heartbeat`, {
    method: 'POST',
    keepalive: true,
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify({ closing: true }),
  }).catch(() => undefined)
}

function onShow() {
  if (document.visibilityState === 'visible') {
    touched = true
    beat()
  }
}

export function startPresence(path: () => string) {
  currentPath = path
  stopPresence()
  for (const e of EVENTS) window.addEventListener(e, onTouch, { passive: true })
  window.addEventListener('pagehide', onHide)
  document.addEventListener('visibilitychange', onShow)
  window.addEventListener('online', onShow)
  lastTouch = Date.now()
  touched = true
  // The first one waits a few seconds, so the screen's own data loads
  // first instead of queueing behind it on a small server (1.48.0).
  firstBeat = window.setTimeout(beat, 4_000)
  timer = window.setInterval(beat, BEAT_MS)
  // The warning counts down by the second; the check itself is cheap and local.
  checkTimer = window.setInterval(maybeLock, 1_000)
}

export function stopPresence() {
  window.clearInterval(timer)
  window.clearTimeout(firstBeat)
  window.clearInterval(checkTimer)
  lockWarning.value = 0
  for (const e of EVENTS) window.removeEventListener(e, onTouch)
  window.removeEventListener('pagehide', onHide)
  document.removeEventListener('visibilitychange', onShow)
  window.removeEventListener('online', onShow)
}

/** A short "5 min ago" for last-active times. */
export function ago(iso: string | null | undefined): string {
  if (!iso) return 'Never'
  const minutes = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.round(hours / 24)
  if (days < 7) return `${days} day${days === 1 ? '' : 's'} ago`
  return new Date(iso).toLocaleDateString('en-ZM', { day: 'numeric', month: 'short' })
}

export function clock(iso: string | null | undefined): string {
  if (!iso) return ''
  return new Date(iso).toLocaleString('en-ZM', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
