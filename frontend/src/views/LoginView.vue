<!--
  Staff sign in, laid out like the demo's: the logo, email and password, and
  below them the kinds of account, each with what it sees.

  In the demo those cards fill in a demo account. Here they say which kind of
  account you are signing in as, and the server checks that the account
  really is that kind, so a manager never lands on the counter's screens by
  mistake. The last choice is remembered on this computer: the till PC
  usually signs in cashiers, the office PC the accountant.
-->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { session } from '../stores/session'
import { landingPage } from '../services/preferences'
import { api, ApiError } from '../services/api'
import logo from '../assets/logo-full.png'
import Icon from '../components/Icon.vue'
import { install } from '../services/install'
import { reachable } from '../services/offline'
import { loadDevice, passes } from '../services/offlineDevice'

const ROLE_KEY = 'gb-sign-in-role'

const router = useRouter()
const email = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)
interface Account { name: string; email: string; password?: string }
interface Kind { id: string; label: string; sees: string; accounts: Account[] }
const roles = ref<Kind[]>([])
const rolesLoading = ref(true)
const rolesFailed = ref(false)
const roleId = ref('')

const chosen = computed(() => roles.value.find((r) => r.id === roleId.value) ?? null)
// Test mode (scripts\test-sign-in.ps1): passwords come filled in.
const testMode = computed(() => roles.value.some((r) => r.accounts.some((a) => a.password)))

function remember(id: string) {
  try {
    localStorage.setItem(ROLE_KEY, id)
  } catch {
    /* private window */
  }
}

// One tap, like the demo's account cards: a kind with one account fills its
// email straight in; a kind with several shows their names to choose from.
function pick(kind: Kind) {
  roleId.value = kind.id
  error.value = ''
  remember(kind.id)
  if (kind.accounts.length === 1) choosePerson(kind.accounts[0])
  else if (!kind.accounts.length) {
    email.value = ''
    focus('email')
  }
}

function choosePerson(account: Account) {
  email.value = account.email
  password.value = account.password ?? ''
  // The cursor waits in the password box: type it, or in test mode just
  // press Enter.
  focus('password')
}

function focus(id: string) {
  window.setTimeout(() => document.getElementById(id)?.focus(), 0)
}

// The hosted test system says how to use the test accounts, instead of the
// "switch test mode off" warning meant for a counter computer.
const demo = ref(false)

onMounted(async () => {
  // People prepared for offline on this device can use the offline sign-in
  // when the server cannot be reached.
  loadDevice().catch(() => undefined)
  api.get<{ environment?: string }>('/health').then((h) => { demo.value = h.environment === 'demo' }).catch(() => undefined)
  await loadRoles()
})

async function loadRoles() {
  rolesLoading.value = true
  rolesFailed.value = false
  try {
    roles.value = await api.signInRoles()
    let saved = ''
    try {
      saved = localStorage.getItem(ROLE_KEY) ?? ''
    } catch {
      /* private window */
    }
    const kind = roles.value.find((r) => r.id === saved)
    if (kind && !roleId.value && !email.value && !password.value && !busy.value) {
      roleId.value = kind.id
      if (kind.accounts.length === 1) choosePerson(kind.accounts[0])
    }
  } catch {
    // Without the list, sign-in still works: the role is simply not checked.
    roles.value = []
    rolesFailed.value = true
  } finally {
    rolesLoading.value = false
  }
}

// Two-step sign-in: after the password, the six-digit code from the phone.
const ticket = ref('')
// How the second step is done: the authenticator app, or a code by email.
const codeBy = ref<'app' | 'email'>('app')
const sentTo = ref('')
const resendIn = ref(0)
let resendTimer: number | undefined
function startResendClock() {
  resendIn.value = 60
  window.clearInterval(resendTimer)
  resendTimer = window.setInterval(() => {
    resendIn.value = Math.max(0, resendIn.value - 1)
    if (!resendIn.value) window.clearInterval(resendTimer)
  }, 1000)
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
    error.value = e instanceof ApiError ? e.message : 'Could not send a new code.'
  }
}
const code = ref('')
const codeBox = ref<HTMLInputElement | null>(null)
// "Trust this device": off unless ticked, and only offered to accounts the
// owners allow it for (never owners or IT).
const mayTrust = ref(false)
const trust = ref(false)
// The emailed code's own clock, so the person sees when it runs out.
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
const codeClock = computed(() => `${Math.floor(codeLeft.value / 60)}:${String(codeLeft.value % 60).padStart(2, '0')}`)
// Pasting "123 456" or "Your code is 123456" keeps only the digits.
function pasted(e: ClipboardEvent) {
  const text = e.clipboardData?.getData('text') ?? ''
  const digits = text.replace(/\D/g, '')
  if (digits.length === 6) {
    e.preventDefault()
    code.value = digits
  }
}

async function submitCode() {
  error.value = ''
  busy.value = true
  try {
    const typed = code.value.replace(/\s/g, '')
    const result = await session.signInCode(ticket.value, typed, mayTrust.value && trust.value, email.value)
    remember(result.user.role_id)
    ticket.value = ''
    router.replace(result.user.must_change_password ? '/change-password' : landingPage(session.can))
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Something went wrong. Try again.'
    code.value = ''
    if (e instanceof ApiError && e.message.includes('password again')) ticket.value = ''
  } finally {
    busy.value = false
  }
}

async function submit() {
  if (ticket.value) return submitCode()
  error.value = ''
  if (roles.value.length && !roleId.value) {
    error.value = 'Choose the kind of account you are signing in as.'
    return
  }
  busy.value = true
  try {
    const result = await session.signIn(email.value, password.value, roleId.value || undefined)
    if (result.needs_code) {
      ticket.value = result.ticket ?? ''
      codeBy.value = result.code_by === 'email' ? 'email' : 'app'
      sentTo.value = result.sent_to ?? ''
      mayTrust.value = !!result.may_trust
      trust.value = false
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
    remember(result.user.role_id)
    router.replace(result.user.must_change_password ? '/change-password' : landingPage(session.can))
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Something went wrong. Try again.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="screen">
    <form class="card" @submit.prevent="submit">
      <img :src="logo" alt="The Green Buffet" class="logo" width="140" height="48" />

      <h1>Staff sign in</h1>

      <p v-if="demo" class="test">
        <b>Test accounts.</b> Pick an account below, then press Sign in. Each kind of account sees its own
        screens.
      </p>
      <p v-else-if="testMode" class="test">
        <b>Test mode.</b> Tap your card and press Enter. Switch this off before real use.
      </p>

      <p v-if="chosen" class="as" aria-live="polite">
        Signing in as <b>{{ chosen.label }}</b>
        <button type="button" class="change" @click="roleId = ''">Change</button>
      </p>

      <template v-if="ticket">
        <p class="as">Two-step sign-in for <b>{{ email }}</b></p>
        <p v-if="codeBy === 'email'" class="hint">We emailed a six-digit code to <b>{{ sentTo }}</b>.
          Nobody at the restaurant will ever ask you for it.</p>
        <label for="code">{{ codeBy === 'email' ? 'Code from the email' : 'Code from your authenticator app' }}</label>
        <input id="code" ref="codeBox" v-model="code" inputmode="numeric" autocomplete="one-time-code"
               maxlength="11" placeholder="123456" required class="code" @paste="pasted" />
        <p v-if="codeBy === 'email'" class="hint" aria-live="polite">
          <template v-if="codeLeft > 0">This code works for another <b>{{ codeClock }}</b>.</template>
          <template v-else><b>This code has run out.</b> Send a new one below.</template>
        </p>
        <details v-if="codeBy === 'email'" class="help">
          <summary>The email has not come</summary>
          <p>Emails can take a minute. Look in Spam or Promotions, and check the address above is yours.
            Then press "Send a new code": only the newest code works. Still nothing? Type one of your recovery
            codes, or ask an owner or IT to reset your sign-in.</p>
        </details>
        <p v-else class="hint">Lost your phone? Type one of your recovery codes instead.</p>
        <label v-if="mayTrust" class="trust">
          <input v-model="trust" type="checkbox" />
          <span>Trust this device (up to 7 days)<small>Only on your own phone or computer, never on a shared till.
            You will still need your password.</small></span>
        </label>
        <button v-if="codeBy === 'email'" type="button" class="change" :disabled="resendIn > 0" @click="resend">
          {{ resendIn > 0 ? `Send a new code in ${resendIn} s` : 'Send a new code' }}
        </button>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <button class="go" :disabled="busy || code.replace(/\s/g, '').length < 6">{{ busy ? 'Checking…' : 'Sign in' }}</button>
        <button type="button" class="change" @click="ticket = ''; code = ''; error = ''">Back</button>
      </template>
      <template v-else>
      <label for="email">Email</label>
      <input id="email" v-model="email" type="email" autocomplete="username" required />

      <label for="password">Password</label>
      <input id="password" v-model="password" type="password" autocomplete="current-password" required />

      <p v-if="error" class="error" role="alert">{{ error }}</p>

      <button class="go" :disabled="busy">
        {{ busy ? 'Signing in…' : chosen ? `Sign in as ${chosen.label}` : 'Sign in' }}
      </button>
      <RouterLink to="/forgot-password" class="forgot">Forgot your password?</RouterLink>
      </template>

      <p v-if="rolesLoading && !ticket" class="hint" role="status">Loading account types… You can enter your email and password now.</p>
      <p v-if="rolesFailed && !ticket" class="hint" role="status">Account types could not load. You can still sign in. <button type="button" class="change" @click="loadRoles">Retry</button></p>
      <template v-if="roles.length && !ticket">
        <hr />
        <p class="label" id="kinds">I am signing in as</p>
        <div class="kinds" role="radiogroup" aria-labelledby="kinds">
          <div v-for="r in roles" :key="r.id" class="kind-wrap" :class="{ on: r.id === roleId }">
            <button
              type="button"
              role="radio"
              class="kind"
              :aria-checked="r.id === roleId"
              @click="pick(r)"
            >
              <b>{{ r.label }}</b>
              <span>{{ r.sees }}</span>
              <small v-if="r.accounts.length === 1" class="who">{{ r.accounts[0].name }} · {{ r.accounts[0].email }}</small>
              <small v-if="r.accounts.length === 1 && r.accounts[0].password" class="who test-pw">
                Test password: <code>{{ r.accounts[0].password }}</code></small>
              <small v-else-if="!r.accounts.length" class="who none">Enter your account email to sign in.</small>
            </button>
            <div v-if="r.id === roleId && r.accounts.length > 1" class="people">
              <button
                v-for="a in r.accounts"
                :key="a.email"
                type="button"
                class="person"
                :class="{ on: email === a.email }"
                @click="choosePerson(a)"
              >{{ a.name }}<template v-if="a.password"> · <code>{{ a.password }}</code></template></button>
            </div>
          </div>
        </div>
        <p v-if="testMode" class="hint test-note">
          Tap a card and the email and test password are filled in, then press Sign in.
        </p>
        <p class="hint">
          Choose your account type, enter your email and password, and sign in. Each kind of
          account only sees what it is allowed to, and the server checks your account really is the
          kind you chose.
        </p>
      </template>

      <p class="hint">
        Trouble signing in? Use "Forgot your password?", or ask an owner or manager.
      </p>
      <RouterLink v-if="!reachable && passes.length" to="/offline-unlock" class="install offline-way"
        @click="session.needsOfflineUnlock.value = true">
        <Icon name="alert" :size="18" /> No connection to the server? Offline sign-in
      </RouterLink>
      <RouterLink v-if="!install.installed.value" to="/install" class="install">
        <Icon name="phone" :size="18" /> Install the app on this phone or computer
      </RouterLink>
    </form>
  </div>
</template>

<style scoped>
.screen {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 1.5rem 1rem;
  background: radial-gradient(circle at 18% 12%, var(--leaf) 0, transparent 46%), var(--cream);
}
.card {
  width: min(440px, 100%);
  background: var(--paper);
  border-radius: 20px;
  padding: 1.75rem;
  box-shadow: 0 1px 2px rgba(20, 50, 25, 0.06), 0 18px 40px -22px rgba(20, 50, 25, 0.45);
  display: grid;
  gap: 0.5rem;
}
.logo { width: 156px; height: auto; margin-bottom: .2rem; box-sizing: border-box; background: #F7F5EF; padding: 6px 8px; border-radius: 12px; }
/* The logo's brown lettering needs a light plate to show on the dark theme. */
h1 { font-size: 1.75rem; font-weight: 900; margin: 0.4rem 0 0.2rem; color: var(--brown); letter-spacing: -.02em; }
label { font-weight: 700; font-size: 0.9rem; }
input {
  min-height: 46px; padding: 0.6rem 0.8rem; border-radius: 10px;
  border: 1.5px solid var(--line); font: inherit; margin-bottom: 0.3rem;
  background: var(--paper); color: var(--ink);
}
input:focus { outline: none; border-color: var(--green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 25%, transparent); }
.go {
  min-height: 48px; margin-top: 0.6rem; border: 0; border-radius: 999px;
  background: var(--green); color: var(--green-ink); font-weight: 700; font-size: 1rem; cursor: pointer;
}
.go:disabled { opacity: 0.6; cursor: not-allowed; }

.as {
  display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; margin: 0 0 .4rem;
  padding: .55rem .8rem; border-radius: 10px; font-size: .95rem;
  background: var(--leaf-soft); color: var(--green-deep);
}
.change { margin-left: auto; background: none; border: 0; padding: 0; font: inherit; font-weight: 700; color: var(--green-deep); text-decoration: underline; cursor: pointer; }

hr { border: 0; border-top: 1px solid var(--line); margin: 1rem 0 .4rem; width: 100%; }
.label { font-weight: 700; margin: 0 0 .2rem; }
.test { margin: 0 0 .3rem; padding: .55rem .8rem; border-radius: 10px; background: var(--warn-soft); color: var(--warn); font-size: .9rem; }
.kinds { display: grid; gap: .5rem; }
.kind-wrap { border: 1.5px solid var(--line); border-radius: 12px; background: var(--paper); overflow: hidden; }
.kind-wrap:hover { border-color: color-mix(in srgb, var(--green) 50%, var(--line)); }
.kind-wrap.on { border-color: var(--green); background: color-mix(in srgb, var(--leaf-soft) 60%, var(--paper)); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 18%, transparent); }
.kind {
  width: 100%; border: 0 !important; background: none !important;
  display: grid; gap: .15rem; text-align: left; padding: .75rem .9rem; border-radius: 12px;
  border: 1.5px solid var(--line); background: var(--paper); color: var(--ink); font: inherit; cursor: pointer;
}
.kind b { font-size: 1rem; }
.kind span { color: var(--muted); font-size: .9rem; }
.who { color: var(--green-deep); font-weight: 600; font-size: .82rem; overflow-wrap: anywhere; }
.who.none { color: var(--muted); font-weight: 400; }
.people { display: flex; flex-wrap: wrap; gap: .4rem; padding: 0 .9rem .8rem; }
.person { border: 1.5px solid var(--line); background: var(--paper); color: var(--ink); border-radius: 999px; padding: .35rem .8rem; font: inherit; font-weight: 600; font-size: .9rem; cursor: pointer; }
.person.on { border-color: var(--green); background: var(--green); color: var(--green-ink); }
.kind:focus-visible { outline: 3px solid color-mix(in srgb, var(--green) 45%, transparent); outline-offset: 2px; }

.error { background: color-mix(in srgb, var(--danger) 12%, var(--paper)); color: var(--danger); padding: 0.6rem 0.8rem; border-radius: 10px; font-size: 0.92rem; margin: 0; }
.hint { font-size: 0.85rem; color: var(--muted); margin: 0.3rem 0 0; }
.help { font-size: 0.85rem; color: var(--muted); margin: 0.4rem 0 0; }
.help summary { cursor: pointer; color: var(--text); min-height: 32px; display: flex; align-items: center; }
.help p { margin: 0.2rem 0 0; }
.trust { display: flex; gap: 0.6rem; align-items: flex-start; margin: 0.8rem 0 0; font-weight: 500; }
.trust input { width: 20px; height: 20px; margin-top: 2px; flex: none; }
.trust small { display: block; font-weight: 400; color: var(--muted); font-size: 0.8rem; margin-top: 0.15rem; }
.code { letter-spacing: .3em; font-weight: 800; font-size: 1.3rem; text-align: center; }
.offline-way { border-color: var(--warn) !important; color: var(--warn) !important; }
.install { display: flex; align-items: center; justify-content: center; gap: .45rem; margin-top: .4rem; min-height: 44px;
  border: 1.5px dashed var(--line); border-radius: 999px; color: var(--green-deep); font-weight: 700; font-size: .9rem;
  text-decoration: none; }
.forgot { display: block; text-align: center; margin-top: .6rem; font-size: .9rem; color: var(--green-deep); font-weight: 700; }
.test-pw code, .person code { font-weight: 700; }
.test-note { font-weight: 600; }
</style>
