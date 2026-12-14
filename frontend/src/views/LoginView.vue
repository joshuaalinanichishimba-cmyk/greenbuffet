<!--
  Staff sign in.

  Email (or, since 1.40.0, a username or staff number) and password, then
  (when the account uses it) a six-digit code sent by email. On a till an
  owner approved for Quick Staff Login, cashier and kitchen staff can use
  their own six-digit PIN instead; on a device that supports it, anyone whose
  role allows it can use a passkey (fingerprint, face or device PIN). The
  server decides all of this; the page only offers what it reports. Nobody chooses a role: the server identifies the account's role
  after the password is checked, and every screen and action is then allowed
  or refused by the server.

  Nothing about who works here is shown before signing in: no names, no
  addresses, no passwords. The only exception is a server whose ENVIRONMENT
  is "demo" (a separate demonstration copy with made-up staff): there, and
  only there, the made-up accounts can be picked from a folded list. The
  server itself refuses to list accounts anywhere else (auth.sign_in_roles).
-->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { session } from '../stores/session'
import { landingPage } from '../services/preferences'
import { api, ApiError, serverWaking } from '../services/api'
import Icon from '../components/Icon.vue'
import AuthLayout from '../components/auth/AuthLayout.vue'
import PasswordInput from '../components/auth/PasswordInput.vue'
import { install } from '../services/install'
import { reachable } from '../services/offline'
import { loadDevice, passes } from '../services/offlineDevice'
import PinPad from '../components/auth/PinPad.vue'
import ConnectionStatus from '../components/auth/ConnectionStatus.vue'
import { retryNow } from '../services/connection'
import {
  checkTill, passkeySignIn, passkeysPossible, pinSignIn, till, tillStaff, type TillPerson,
} from '../services/staffAuth'
import type { LoginResult } from '../services/api'

const router = useRouter()
const email = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)
const emailTouched = ref(false)
// An email address, a username or a staff number: nothing to check here but
// that something was typed; the server answers the same way for all three.
const emailBad = computed(() => false)

// ---- Quick Staff Login: PIN on an approved till ----------------------------------------
const mode = ref<'password' | 'pin'>('password')
const staff = ref<TillPerson[]>([])
const chosen = ref<TillPerson | null>(null)
const pinAccount = ref('')
const pinPad = ref<InstanceType<typeof PinPad> | null>(null)
const pinReady = computed(() => !!chosen.value || pinAccount.value.trim().length > 1)
async function setUpTill() {
  const t = await checkTill()
  if (!t?.quick_login) return
  // Password sign-in is the default, especially for newly registered staff.
  if (t.staff_list) {
    try { staff.value = await tillStaff() } catch { staff.value = [] }
  }
}
function switchMode(next: 'password' | 'pin') {
  mode.value = next
  error.value = ''
  chosen.value = null
}
function finish(result: LoginResult) {
  session.accept(result)
  router.replace(result.user.must_change_password ? '/change-password' : landingPage(session.can))
}
async function withPin(pin: string) {
  error.value = ''
  busy.value = true
  try {
    finish(await pinSignIn(chosen.value?.id ?? pinAccount.value.trim(), pin))
  } catch (e) {
    error.value = explain(e, 'That PIN could not be checked. Try again.')
    pinPad.value?.clear()
  } finally {
    busy.value = false
  }
}

// ---- passkeys: the device's own fingerprint, face or PIN --------------------------------
const canPasskey = passkeysPossible()
async function withPasskey() {
  error.value = ''
  busy.value = true
  try {
    finish(await passkeySignIn())
  } catch (e) {
    error.value = e instanceof ApiError ? explain(e, 'Quick sign-in did not work. Use your email and password.')
      : ((e instanceof Error ? e.message : 'Quick sign-in did not work.') + ' You can always sign in with your email and password.')
  } finally {
    busy.value = false
  }
}

// ---- demonstration server only ------------------------------------------------
const demo = ref(false)
// The hosted test system's made-up accounts and their password, shown on
// this page when the server is set to (DEMO_PUBLIC_PASSWORD). Never a real
// person's account: the server decides which are listed.
const shown = ref<{ password: string; accounts: { name: string; email: string; role_label: string }[] } | null>(null)
async function loadShown() {
  try {
    const r = await api.get<{ password: string; accounts: { name: string; email: string; role_label: string }[] }>('/auth/demo/public')
    shown.value = r.accounts.length ? r : null
  } catch {
    shown.value = null
  }
}
function signInAs(a: { email: string }) {
  if (!shown.value || busy.value) return
  email.value = a.email
  password.value = shown.value.password
  submit()
}
async function loadDemo() {
  try {
    const h = await api.get<{ environment?: string }>('/health')
    demo.value = h.environment === 'demo'
    // Never request the public demonstration credentials outside a confirmed demo environment.
    if (demo.value) await loadShown()
  } catch {
    demo.value = false
  }
}
onMounted(() => {
  // People prepared for offline on this device can use the offline sign-in
  // when the server cannot be reached.
  loadDevice().catch(() => undefined)
  setUpTill()
  loadDemo()
})

// What went wrong, in words for staff, saying only what the answer shows
// (1.41.0). Any failure to get an answer also re-checks the connection, so
// the line above the form says why.
function explain(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    if (e.status === 0 && e.serverState === 'starting') {
      void retryNow()
      return 'The server is starting. This may take a moment. Try again in a few seconds.'
    }
    if (e.status === 0 && e.serverState) {
      void retryNow()
      return 'The server is not answering yet. It may be starting; try again in a moment.'
    }
    if (e.status === 0) {
      void retryNow()
      return navigator.onLine === false ? 'This device has no internet connection.'
        : 'Unable to connect to Green Buffet. Please try again.'
    }
    if (e.status === 503 && e.serverState === 'starting') {
      void retryNow()
      return 'The server is starting. This may take a moment. Try again in a few seconds.'
    }
    if (e.status === 502 || e.status === 504) {
      void retryNow()
      return 'The server is not answering yet. It may be starting; try again in a moment.'
    }
    if (e.status === 503) return 'The system is temporarily unavailable. Please try again shortly.'
    return e.message
  }
  return fallback
}

// ---- two-step: the emailed code ---------------------------------------------------
const ticket = ref('')
const codeBy = ref<'email' | 'app'>('email')
const sentTo = ref('')
const resendIn = ref(0)
let resendTimer: number | undefined
function startResendClock(seconds = 60) {
  resendIn.value = seconds
  window.clearInterval(resendTimer)
  resendTimer = window.setInterval(() => {
    resendIn.value = Math.max(0, resendIn.value - 1)
    if (!resendIn.value) window.clearInterval(resendTimer)
  }, 1000)
}
const code = ref('')
const codeBox = ref<HTMLInputElement | null>(null)
const mayTrust = ref(false)
const trust = ref(false)
// 1.49.0: how long the owners let management devices be remembered, and an
// optional name for this device ("My office laptop") shown under My devices.
const trustDays = ref(0)
const deviceName = ref('')
// A till approved on this browser is a shared workplace device: nothing is
// remembered on it and the emailed code is always asked for.
const shared = computed(() => !!till.value?.approved)
const codeLeft = ref(0)
let codeTimer: number | undefined
function startCodeClock(seconds: number) {
  codeLeft.value = seconds
  window.clearInterval(codeTimer)
  if (!seconds) return
  codeTimer = window.setInterval(() => {
    codeLeft.value = Math.max(0, codeLeft.value - 1)
    if (!codeLeft.value) window.clearInterval(codeTimer)
  }, 1000)
}
onBeforeUnmount(() => { window.clearInterval(resendTimer); window.clearInterval(codeTimer) })
const codeClock = computed(() => `${Math.floor(codeLeft.value / 60)}:${String(codeLeft.value % 60).padStart(2, '0')}`)
function pasted(e: ClipboardEvent) {
  const digits = (e.clipboardData?.getData('text') ?? '').replace(/\D/g, '')
  if (digits.length === 6) {
    e.preventDefault()
    code.value = digits
  }
}

async function resend() {
  error.value = ''
  try {
    const r = await api.post<{ ticket: string; sent_to: string; code_seconds?: number }>('/auth/login/resend', { ticket: ticket.value })
    ticket.value = r.ticket
    sentTo.value = r.sent_to
    code.value = ''
    startResendClock()
    startCodeClock(r.code_seconds ?? 300)
  } catch (e) {
    error.value = explain(e, 'A new code could not be sent.')
  }
}

function leaveCode() {
  ticket.value = ''
  code.value = ''
  error.value = ''
  window.clearInterval(codeTimer)
  window.clearInterval(resendTimer)
}

async function submitCode() {
  error.value = ''
  busy.value = true
  try {
    const result = await session.signInCode(ticket.value, code.value.replace(/\s/g, ''), mayTrust.value && trust.value,
      email.value, shared.value, trust.value ? deviceName.value.trim() : '')
    ticket.value = ''
    router.replace(result.user.must_change_password ? '/change-password' : landingPage(session.can))
  } catch (e) {
    error.value = explain(e, 'That code could not be checked. Try again.')
    code.value = ''
    if (e instanceof ApiError && e.message.includes('password again')) leaveCode()
  } finally {
    busy.value = false
  }
}

async function submit() {
  if (ticket.value) return submitCode()
  error.value = ''
  emailTouched.value = true
  if (emailBad.value) return
  busy.value = true
  try {
    // No role is sent: the server works out the account's role itself.
    const result = await session.signIn(email.value.trim(), password.value, undefined, shared.value)
    if (result.needs_code) {
      ticket.value = result.ticket ?? ''
      codeBy.value = result.code_by === 'app' ? 'app' : 'email'
      sentTo.value = result.sent_to ?? ''
      mayTrust.value = !!result.may_trust && !shared.value
      trustDays.value = result.trust_days ?? 0
      trust.value = false
      deviceName.value = ''

      if (codeBy.value === 'email') {
        startResendClock()
        startCodeClock(result.code_seconds ?? 300)
      }
      code.value = ''
      busy.value = false
      await nextTick()
      codeBox.value?.focus()
      return
    }
    router.replace(result.user.must_change_password ? '/change-password' : landingPage(session.can))
  } catch (e) {
    error.value = explain(e, 'Something went wrong. Try again.')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AuthLayout v-if="!ticket" title="Staff sign in" lead="Welcome back. Sign in to access your Green Buffet workspace.">
    <ConnectionStatus />
    <p v-if="demo" class="alert warn" role="note"><Icon name="info" :size="18" />
      <span>Demonstration server. Made-up staff and sales only; nothing here is real.</span></p>

    <div v-if="till?.quick_login" class="modes" role="tablist" aria-label="How to sign in">
      <button type="button" role="tab" :aria-selected="mode === 'pin'" :class="{ on: mode === 'pin' }"
              @click="switchMode('pin')">Staff PIN</button>
      <button type="button" role="tab" :aria-selected="mode === 'password'" :class="{ on: mode === 'password' }"
              @click="switchMode('password')">Password</button>
    </div>

    <section v-if="mode === 'pin' && till?.quick_login" class="pin-mode" aria-label="Sign in with your staff PIN">
      <p class="muted-note till-name"><Icon name="check" :size="16" /> {{ till.name }} · approved till</p>
      <template v-if="!chosen && staff.length">
        <p class="pick-title">Who is signing in?</p>
        <ul class="people">
          <li v-for="p in staff" :key="p.id">
            <button type="button" class="person" @click="chosen = p; error = ''">
              <b>{{ p.name }}</b><span>{{ p.role }}</span>
            </button>
          </li>
        </ul>
      </template>
      <template v-else>
        <div v-if="chosen" class="chosen">
          <span><b>{{ chosen.name }}</b> · {{ chosen.role }}</span>
          <button type="button" class="linkish" @click="chosen = null; error = ''">Switch employee</button>
        </div>
        <div v-else class="field">
          <label for="pin-account">Username or staff number</label>
          <input id="pin-account" v-model="pinAccount" class="in" type="text" autocomplete="username"
                 autocapitalize="off" spellcheck="false" />
        </div>
        <PinPad v-if="pinReady" ref="pinPad" :busy="busy" @done="withPin" />
      </template>
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <p class="muted-note">Forgot your PIN? <RouterLink to="/forgot-password?what=pin">Contact your manager to reset your PIN</RouterLink>.</p>
    </section>

    <form v-show="mode === 'password'" novalidate @submit.prevent="submit">
      <div class="field">
        <label for="email">Email, username or staff number</label>
        <input id="email" v-model="email" class="in" type="text" inputmode="email" autocomplete="username"
               autocapitalize="off" spellcheck="false" required :aria-invalid="emailBad ? 'true' : undefined"
               aria-describedby="email-msg" @blur="emailTouched = true" />
      </div>
      <p class="muted-note">Owners, managers, accountants, business analysts and IT administrators: use your registered email and password. On a new device we email you a sign-in code; on a device you chose to trust, the password is enough. Cashier and kitchen staff may use a username or staff number instead.</p>
      <p class="muted-note">New staff without email: use your one-time access code to choose a password before signing in.</p>
      <PasswordInput id="password" v-model="password" label="Password" autocomplete="current-password" />
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy || !email || !password">
        <span v-if="busy" class="spinner" aria-hidden="true" />{{ busy ? 'Signing in…' : 'Sign in' }}
      </button>
      <p v-if="busy && serverWaking" class="alert info" role="status"><Icon name="info" :size="18" />
        <span>The server is starting after a quiet spell. This can take up to a minute; keep this page open.</span></p>
      <nav class="signin-links" aria-label="Sign-in assistance">
        <RouterLink to="/forgot-password" class="forgot">Forgot your password or PIN?</RouterLink>
        <RouterLink to="/activate" class="forgot">New staff? Activate with your access code</RouterLink>
      </nav>
    </form>

    <div v-if="canPasskey && mode === 'password'" class="passkey">
      <button type="button" class="secondary-btn" :disabled="busy" @click="withPasskey">
        <Icon name="phone" :size="18" /> Sign in with fingerprint, Face ID or device PIN
      </button>
      <p class="muted-note">Use a quick sign-in method you previously set up. Not set up yet? Sign in with your email and password first, then choose <b>Set up quick sign-in</b> under My profile → Security.
        <RouterLink to="/help/sign-in">How quick sign-in works</RouterLink></p>
      <p v-if="shared" class="muted-note"><Icon name="info" :size="14" /> This is a shared workplace device. Your sign-in will not be remembered here.</p>
    </div>

    <section class="signin-support" aria-label="Sign-in support and app installation">
      <h2 class="support-heading">Help &amp; installation</h2>
    <details class="help signin-help">
      <summary>Need help signing in?</summary>
      <ul>
        <li>Forgot your password: use <b>Forgot your password or PIN?</b> above. With an email address, the link goes there; without one, your manager is told.</li>
        <li>Staff without email: ask your manager or an owner for a new access code. Management and IT accounts must recover their registered email or contact an owner for authorized account recovery.</li>
        <li>New here: use <b>New staff? Activate with your access code</b> with the code your manager gave you.</li>
        <li>Account locked after wrong passwords: it unlocks by itself after a few minutes, or straight away with a password reset.</li>
      </ul>
    </details>

    <div class="extras">
      <RouterLink v-if="!reachable && passes.length" to="/offline-unlock" class="secondary"
        @click="session.needsOfflineUnlock.value = true"><Icon name="alert" :size="18" /> Offline sign-in</RouterLink>
      <RouterLink to="/install" class="install"><Icon name="phone" :size="18" /> {{ install.installed.value ? 'App installation & device guide' : 'Install the app on this device' }}</RouterLink>
    </div>
    </section>

    <details v-if="demo && shown" class="shown">
      <summary>Try a demo account</summary>
      <p class="muted-note">Only for this demonstration system. Choose a test role to explore with made-up data; no password needs to be entered.</p>
      <ul class="shown-list">
        <li v-for="a in shown.accounts" :key="a.email">
          <button type="button" class="shown-account" :disabled="busy" @click="signInAs(a)">
            <span class="shown-role">{{ a.role_label }}</span>
            <span class="shown-email">{{ a.email }}</span>
          </button>
        </li>
      </ul>
    </details>

  </AuthLayout>

  <AuthLayout v-else title="Enter your sign-in code" icon="mail"
              :lead="codeBy === 'email' ? `We sent a six-digit code to ${sentTo}.` : 'Type your six-digit code.'"
              :back="{ label: 'Back' }" @back="leaveCode">
    <form novalidate @submit.prevent="submitCode">
      <div class="field">
        <label for="code">Six-digit code</label>
        <input id="code" ref="codeBox" v-model="code" class="in code" inputmode="numeric" autocomplete="one-time-code"
               maxlength="11" placeholder="123456" required aria-describedby="code-time" @paste="pasted" />
        <p v-if="codeBy === 'email'" id="code-time" class="muted-note" aria-live="polite">
          <template v-if="codeLeft > 0">Works for another <b>{{ codeClock }}</b>. Only the newest code works.</template>
          <template v-else><b>This code has expired.</b> Send a new one.</template>
        </p>
      </div>
      <label v-if="mayTrust && trustDays > 0" class="trust">
        <input v-model="trust" type="checkbox" />
        <span>Trust this device for {{ trustDays }} {{ trustDays === 1 ? 'day' : 'days' }}<small>You will not need an email
          code on this device until then. Your password is still needed, and you can remove this device at any time under
          My profile → Security. Only tick this on your own phone or computer, never on a shared or public device.</small></span>
      </label>
      <div v-if="mayTrust && trust" class="field">
        <label for="device-name">Name this device (optional)</label>
        <input id="device-name" v-model="deviceName" class="in" maxlength="60" placeholder="e.g. My office laptop" autocomplete="off" />
      </div>
      <p v-if="shared" class="muted-note"><Icon name="info" :size="14" /> This is a shared workplace device, so it will not be remembered. You will be asked for a code each time.</p>
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy || code.replace(/\s/g, '').length < 6">
        <span v-if="busy" class="spinner" aria-hidden="true" />{{ busy ? 'Checking…' : 'Verify and sign in' }}
      </button>
      <button v-if="codeBy === 'email'" type="button" class="secondary" :disabled="resendIn > 0" @click="resend">
        {{ resendIn > 0 ? `Send a new code in ${resendIn} s` : 'Send a new code' }}
      </button>
    </form>
    <details class="help">
      <summary>The email has not arrived</summary>
      <ul>
        <li>It can take a minute. Check Spam, Junk or Promotions.</li>
        <li>Check that {{ sentTo || 'the address' }} is your email.</li>
        <li>Still nothing: use quick sign-in if you set it up on this device, or ask an owner to help you recover your account.</li>
      </ul>
    </details>
    <p class="muted-note">Nobody at the restaurant will ever ask you for this code.</p>
  </AuthLayout>
</template>

<style scoped>
.modes { display: grid; grid-template-columns: 1fr 1fr; gap: 0.25rem; padding: 0.25rem; border-radius: 12px;
  background: var(--leaf-soft); margin-bottom: 1rem; }
.modes button { min-height: 44px; border: 0; border-radius: 9px; background: transparent; color: var(--ink);
  font-weight: 600; cursor: pointer; font-family: inherit; }
.modes button.on { background: var(--paper); box-shadow: var(--shadow); color: var(--green-deep); }
.pin-mode { display: grid; gap: 0.9rem; }
.till-name { display: flex; align-items: center; gap: 0.35rem; margin: 0; }
.pick-title { margin: 0; font-weight: 600; }
.people { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 0.5rem; }
.person { width: 100%; min-height: 64px; display: grid; gap: 0.15rem; text-align: left; padding: 0.6rem 0.75rem;
  border-radius: 12px; border: 1px solid var(--line); background: var(--leaf-soft); color: var(--ink); cursor: pointer;
  font-family: inherit; }
.person span { color: var(--muted); font-size: 0.85rem; }
.person:hover, .person:focus-visible { border-color: var(--green); }
.chosen { display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
.passkey { margin-top: 1rem; display: grid; gap: 0.35rem; justify-items: center; }
.secondary-btn { width: 100%; min-height: 46px; display: inline-flex; align-items: center; justify-content: center;
  gap: 0.45rem; border-radius: 12px; border: 1px solid var(--line); background: var(--leaf-soft); color: var(--ink);
  font-weight: 600; cursor: pointer; font-family: inherit; }
.secondary-btn:hover:not(:disabled) { border-color: var(--green); }

.shown { margin-top: .75rem; padding: .75rem .85rem; border: 1px solid var(--line); border-radius: 12px; }
.shown summary { cursor: pointer; min-height: 32px; font-weight: 700; color: var(--ink); }
.shown[open] summary { margin-bottom: .65rem; }
.shown-account:focus-visible, .secondary-btn:focus-visible { outline: 3px solid var(--green); outline-offset: 2px; }
.shown-list { list-style: none; margin: 0.6rem 0 0; padding: 0; display: grid; gap: 0.45rem; }
.shown-account {
  width: 100%; display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; text-align: left;
  min-height: 44px; padding: 0.55rem 0.8rem; border-radius: 10px; border: 1px solid var(--line);
  background: var(--leaf-soft); color: var(--ink); cursor: pointer;
}
.shown-account:hover:not(:disabled), .shown-account:focus-visible { border-color: var(--green); }
.shown-role { font-weight: 700; color: var(--green-deep); }
.shown-email { color: var(--muted); font-size: 0.9rem; overflow-wrap: anywhere; text-align: right; }

.signin-links { display: flex; flex-wrap: wrap; justify-content: center; gap: 0 .9rem; }
.forgot { color: var(--green-deep); font-weight: 600; font-size: .88rem; min-height: 40px; display: inline-flex; align-items: center; text-align: center; }
.code { letter-spacing: .35em; font-weight: 800; font-size: 1.35rem; text-align: center; }
.trust { display: flex; gap: .6rem; align-items: flex-start; font-weight: 500; font-size: .92rem; }
.trust input { width: 20px; height: 20px; margin-top: 2px; flex: none; }
.trust small { display: block; font-weight: 400; color: var(--muted); font-size: .8rem; margin-top: .15rem; }
.signin-support { display: grid; gap: .55rem; margin-top: .65rem; padding: .8rem .9rem; border: 1px solid var(--line); background: var(--leaf-soft); border-radius: 12px; }
.support-heading { margin: 0; font-size: .9rem; font-weight: 750; color: var(--ink); }
.signin-help { margin: 0; padding-top: .3rem; }
.signin-help summary { cursor: pointer; color: var(--green-deep); font-size: .9rem; font-weight: 650; min-height: 40px; display: flex; align-items: center; }
.signin-help summary:focus-visible, .install:focus-visible { outline: 3px solid var(--green); outline-offset: 2px; border-radius: 6px; }
.extras { display: grid; gap: .4rem; }
.install { display: inline-flex; align-items: center; justify-content: center; gap: .4rem; min-height: 40px;
  color: var(--green-deep); font-size: .88rem; font-weight: 650; text-decoration: none; border: 1px solid var(--line); border-radius: 9px; background: var(--paper); padding: .45rem .6rem; }
.install:hover { border-color: var(--green); }
@media (max-width: 480px) {
  .shown-account { align-items: flex-start; flex-direction: column; gap: .2rem; }
  .shown-email { text-align: left; }
  .signin-links { flex-direction: column; align-items: center; }
}
</style>
