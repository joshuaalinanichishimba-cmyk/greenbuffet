import { computed, ref } from 'vue'
import { COOKIE_SESSION, api, setToken, getToken, type LoginResult, type User } from '../services/api'

const EXPIRY_KEY = 'gb-token-expires'

const user = ref<User | null>(null)
const permissions = ref<string[]>([])
const ready = ref(false)
const expiresAt = ref<number | null>(null)
// The screen is locked: the server refuses work until the same person unlocks.
const locked = ref(false)
// Unread notices, kept fresh by the heartbeat.
const unread = ref(0)
// false while the server cannot be reached (network down, load shedding).
const connected = ref(true)
// Signed in on this device with an offline pass and PIN, not by the server.
// Only the till works in this state; the server checks every sale again
// when it arrives.
const offline = ref(false)
const offlineUntil = ref<number | null>(null)
// The app opened with the server out of reach and no offline sign-in yet:
// the offline unlock screen is shown instead of the normal sign-in.
const needsOfflineUnlock = ref(false)
// What an offline sign-in may do. Nothing else is reachable offline anyway,
// because every other screen needs the server.
const OFFLINE_PERMISSIONS = ['pos.use', 'offline.use']

function readExpiry(): number | null {
  try {
    const raw = localStorage.getItem(EXPIRY_KEY)
    return raw ? Number(raw) : null
  } catch {
    return null
  }
}

function writeExpiry(iso: string | null) {
  const value = iso ? new Date(iso).getTime() : null
  expiresAt.value = value
  try {
    value ? localStorage.setItem(EXPIRY_KEY, String(value)) : localStorage.removeItem(EXPIRY_KEY)
  } catch {
    /* private browsing */
  }
}

// Who is signed in, kept on this device so a page reloaded with the network
// down still knows whose till it is. Names and permissions only: the server
// still checks every request, and nothing here signs anyone in.
const ME_KEY = 'gb-me'
function keepMe(u: User | null, p: string[]) {
  try {
    u ? localStorage.setItem(ME_KEY, JSON.stringify({ user: u, permissions: p })) : localStorage.removeItem(ME_KEY)
  } catch {
    /* private browsing */
  }
}
function keptMe(): { user: User; permissions: string[] } | null {
  try {
    const raw = localStorage.getItem(ME_KEY)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

let justTyped = ''

/** The password just used to sign in, once, then forgotten. */

// "Trust this device": a random secret the server gave after a full sign-in.
// On the live system (one address) it is an HttpOnly cookie the page cannot
// read (1.49.0); only across two addresses (staging) is it kept here, per account. It lets the emailed code be skipped on
// this device until it expires; it never stands in for the password, and the
// server stops honouring it after a password change or "not me".
function trustKey(email: string) {
  return `gb-trust:${email.trim().toLowerCase()}`
}
function trustedSecret(email: string): string | undefined {
  try {
    const raw = localStorage.getItem(trustKey(email))
    if (!raw) return undefined
    const kept = JSON.parse(raw) as { secret: string; until: string }
    if (!kept.until || new Date(kept.until).getTime() < Date.now()) {
      localStorage.removeItem(trustKey(email))
      return undefined
    }
    return kept.secret
  } catch {
    return undefined
  }
}
function keepTrust(email: string, secret: string, until: string) {
  try {
    localStorage.setItem(trustKey(email), JSON.stringify({ secret, until }))
  } catch {
    // Without storage the device is simply not remembered.
  }
}
export function forgetTrust(email: string) {
  try {
    localStorage.removeItem(trustKey(email))
  } catch {
    // nothing kept
  }
}

export function takeSignInPassword(): string {
  const value = justTyped
  justTyped = ''
  return value
}

export const session = {
  adoptToken(token: string, expiresAt: string) {
    setToken(token)
    writeExpiry(expiresAt)
  },
  user,
  permissions,
  ready,
  expiresAt,
  locked,
  unread,
  connected,
  offline,
  offlineUntil,
  needsOfflineUnlock,
  signedIn: computed(() => !!user.value),
  can: (code: string) => permissions.value.includes(code),
  canAny: (...codes: string[]) => codes.some((c) => permissions.value.includes(c)),

  async signIn(email: string, password: string, roleId?: string, shared = false) {
    // On a shared till nothing is remembered, so nothing kept is offered either.
    const result = await api.login(email, password, roleId, shared ? undefined : trustedSecret(email), shared)
    // Held in memory only, for one use: when a temporary password must be
    // changed straight away, the "current password" box is already filled.
    justTyped = result.user.must_change_password ? password : ''
    // Two-step sign-in: the caller asks for the code and finishes with signInCode.
    if (result.needs_code) return result
    session.accept(result)
    return result
  },

  async signInCode(ticket: string, code: string, trust = false, email = '', shared = false, deviceName = '') {
    const result = await api.loginCode(ticket, code, trust && !shared, shared, deviceName)
    // Where the app and the server share one address (the live system) the
    // server keeps the remembered-device secret in an HttpOnly cookie and the
    // page never sees it; trust_token is then empty and nothing is stored here.
    if (result.trust_token && email) keepTrust(email, result.trust_token, result.trust_until ?? '')
    session.accept(result)
    return result
  },

  async signInDemo(key: string, userId: string) {
    const result = await api.demoSignIn(key, userId)
    session.accept(result)
    return result
  },

  accept(result: LoginResult) {
    locked.value = false
    offline.value = false
    offlineUntil.value = null
    needsOfflineUnlock.value = false
    setToken(result.cookie_session ? COOKIE_SESSION : result.token)
    writeExpiry(result.expires_at)
    user.value = result.user
    permissions.value = result.permissions
    keepMe(result.user, result.permissions)
  },

  async restore() {
    if (!getToken()) {
      ready.value = true
      return
    }
    const expiry = readExpiry()
    if (expiry && expiry <= Date.now()) {
      // Expired while the tab was closed: clear it rather than firing a doomed request.
      session.signOut()
      ready.value = true
      return
    }
    // Opening the app with a sign-in that has not expired: the screens open
    // at once from what this device kept (name and permissions only, never a
    // password or a code), and the server confirms the sign-in in the
    // background. Before 1.37.0 nothing appeared until the server answered,
    // which on the free hosted server could be most of a minute after it slept.
    // Nothing is shown that the server has not sent: every page still asks
    // the server for its data, and the server checks the sign-in each time.
    // With the device offline the old order stands: the offline sign-in
    // (pass and PIN) is needed, and a kept sign-in opens nothing by itself.
    const kept = keptMe()
    const online = typeof navigator === 'undefined' || navigator.onLine !== false
    if (kept && online) {
      user.value = kept.user
      permissions.value = kept.permissions
      expiresAt.value = expiry
      ready.value = true
      void session.confirm()
      return
    }
    try {
      await session.confirm(true)
    } finally {
      ready.value = true
    }
  },

  /**
   * Asks the server whether this device's sign-in is still good, and takes
   * its latest name and permissions. A refusal signs out; no answer at all
   * leads to the offline sign-in. Screens are told either way, so the page
   * on view is checked again (a permission taken away closes it).
   */
  async confirm(waiting = false) {
    try {
      const result = await api.me()
      const before = JSON.stringify([user.value?.must_change_password, user.value?.two_step_required, permissions.value])
      user.value = result.user
      permissions.value = result.permissions
      expiresAt.value = readExpiry()
      keepMe(result.user, result.permissions)
      const after = JSON.stringify([result.user.must_change_password, result.user.two_step_required, result.permissions])
      if (!waiting && before !== after) window.dispatchEvent(new CustomEvent('gb-session-checked'))
    } catch (e) {
      const status = (e as { status?: number }).status
      // The server could not be reached at all (status 0). Opening the app
      // like this needs the offline sign-in (pass and PIN): the saved sign-in
      // is kept for when the server is back, but it does not open anything
      // by itself. Any other answer (wrong, expired, stopped account) means
      // the sign-in is no longer good, and never leads to offline access.
      if (status === 0 && keptMe()) {
        if (!offline.value) {
          user.value = null
          permissions.value = []
        }
        connected.value = false
        needsOfflineUnlock.value = true
        if (!waiting) window.dispatchEvent(new CustomEvent('gb-session-checked'))
      } else if (status === 401 || status === 403 || status === 0 || waiting) {
        setToken(null)
        writeExpiry(null)
        keepMe(null, [])
        user.value = null
        permissions.value = []
        if (!waiting) window.dispatchEvent(new CustomEvent('gb-session-checked'))
      }
      // 423 (locked) and 428 (two-step) are handled by their own events.
    }
  },

  /** After a good offline unlock: a till-only session for the pass holder. */
  enterOffline(p: { uid: string; name: string; role: string; exp: number }) {
    user.value = {
      id: p.uid, name: p.name, email: '', role_id: 'offline', role_label: `${p.role} (offline)`, is_active: true,
      must_change_password: false,
    }
    permissions.value = [...OFFLINE_PERMISSIONS]
    offline.value = true
    offlineUntil.value = p.exp * 1000
    needsOfflineUnlock.value = false
    locked.value = false
    connected.value = false
  },

  /** Ends an offline sign-in. The saved online sign-in, if any, is untouched. */
  leaveOffline() {
    offline.value = false
    offlineUntil.value = null
    user.value = null
    permissions.value = []
  },

  /** Keeps the signed-in details in step after the user edits their own account. */
  update(next: User) {
    user.value = next
    keepMe(next, permissions.value)
  },

  /** Ends this device's session on the server too (best effort), then here. */
  async signOutEverywhere(handOver = false) {
    // Offline there is no server session to end: the person is simply
    // signed out here and the offline sign-in screen comes back.
    if (offline.value) {
      session.leaveOffline()
      needsOfflineUnlock.value = true
      return
    }
    try {
      if (getToken()) await api.logout(handOver)
    } catch {
      /* already ended, or offline: the token is dropped here either way */
    }
    // Other open tabs of the app on this browser sign out too (1.49.0).
    try {
      const tabs = new BroadcastChannel('gb-auth')
      tabs.postMessage({ type: 'signout' })
      tabs.close()
    } catch { /* older browser: the other tabs find out on their next request */ }
    session.signOut()
  },

  signOut() {
    locked.value = false
    offline.value = false
    offlineUntil.value = null
    unread.value = 0
    setToken(null)
    writeExpiry(null)
    keepMe(null, [])
    user.value = null
    permissions.value = []
  },
}
