<!--
  Forgot password, and the page the emailed link opens.

  /forgot-password asks for the email and always gives the same answer, so
  it cannot be used to find out who works here. The emailed link is
  /reset-password#token=...: the part after the # never leaves the browser,
  so the token is never written in a server log. The page takes the token,
  removes it from the address bar and the browser history, checks the link
  is still good before asking for a password, and then sets the new one. The
  link works once, for 10 minutes, and signs out every device that was
  signed in. Both the "check your email" screen and the new password form
  show the minutes and seconds left, counted from what the server says, so a
  phone with the wrong time still shows the right figure.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, api } from '../services/api'
import logo from '../assets/logo-full.png'

const route = useRoute()
const router = useRouter()
const token = ref('')
const email = ref('')
const next = ref('')
const again = ref('')
const show = ref(false)
const busy = ref(false)
const error = ref('')
const done = ref('')
// For a link: checking, usable, or why it cannot be used.
const link = ref<{ state: 'checking' | 'usable' | 'unusable'; reason?: string; email?: string }>({ state: 'checking' })

// The countdown. The deadline is set from the seconds the server gave, and
// the clock only redraws once a second.
const deadline = ref(0)
const nowMs = ref(Date.now())
let tick: number | undefined
const secondsLeft = computed(() => Math.max(0, Math.ceil((deadline.value - nowMs.value) / 1000)))
const clock = computed(() => {
  const s = secondsLeft.value
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
})
const expired = computed(() => deadline.value > 0 && secondsLeft.value === 0)

function startCountdown(seconds: number) {
  deadline.value = Date.now() + seconds * 1000
  nowMs.value = Date.now()
  window.clearInterval(tick)
  tick = window.setInterval(() => {
    nowMs.value = Date.now()
    if (secondsLeft.value === 0) {
      window.clearInterval(tick)
      // On the password form an expired link can no longer be used, so say so
      // instead of letting someone type a password that will be refused.
      if (token.value && link.value.state === 'usable' && !done.value) {
        link.value = { state: 'unusable', reason: 'That link has expired. Ask for a new one.' }
      }
    }
  }, 1000)
}

onBeforeUnmount(() => window.clearInterval(tick))

function takeToken(): string {
  const fromHash = new URLSearchParams(window.location.hash.replace(/^#/, '')).get('token') ?? ''
  // Links sent before version 1.28.2 put the token in ?token=.
  return fromHash || (route.query.token as string) || ''
}

onMounted(async () => {
  token.value = takeToken()
  if (!token.value) return
  // Out of the address bar and the history, so it is not left behind on a
  // shared computer or shown to whoever looks at the screen next.
  window.history.replaceState(null, '', '/reset-password')
  try {
    const r = await api.post<{ usable: boolean; reason?: string; email?: string; seconds_left?: number }>(
      '/auth/password/reset/check', { token: token.value })
    link.value = r.usable ? { state: 'usable', email: r.email } : { state: 'unusable', reason: r.reason }
    if (r.usable && r.seconds_left !== undefined) startCountdown(r.seconds_left)
  } catch (e) {
    link.value = { state: 'unusable', reason: e instanceof ApiError ? e.message : 'The link could not be checked. Try again.' }
  }
})

function askAgain() {
  token.value = ''
  error.value = ''
  done.value = ''
  deadline.value = 0
  window.clearInterval(tick)
  router.replace('/forgot-password')
}

async function ask() {
  busy.value = true
  error.value = ''
  try {
    const r = await api.post<{ message: string; expires_in_seconds?: number }>('/auth/password/forgot',
      { email: email.value })
    done.value = r.message
    startCountdown(r.expires_in_seconds ?? 600)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Something went wrong. Try again.'
  } finally {
    busy.value = false
  }
}

async function reset() {
  error.value = ''
  if (next.value !== again.value) {
    error.value = 'The two passwords are not the same.'
    return
  }
  if (next.value.length < 10) {
    error.value = 'Use at least 10 characters. A short sentence you will remember works well.'
    return
  }
  busy.value = true
  try {
    await api.post('/auth/password/reset', { token: token.value, new_password: next.value })
    done.value = 'Your password is changed and every device that was signed in has been signed out. Sign in with the new one.'
    window.clearInterval(tick)
    deadline.value = 0
    next.value = ''
    again.value = ''
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Something went wrong. Try again.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="screen">
    <div class="card">
      <img :src="logo" alt="The Green Buffet" class="logo" width="140" height="48" />
      <template v-if="done">
        <h1>{{ token ? 'Password changed' : 'Check your email' }}</h1>
        <p>{{ done }}</p>
        <div v-if="!token && deadline" class="timer" :class="{ low: secondsLeft <= 60, over: expired }">
          <template v-if="!expired">
            <span class="label">The link stops working in</span>
            <span class="time" role="timer" :aria-label="`${clock} left`">{{ clock }}</span>
          </template>
          <span v-else class="label">The link has expired. Ask for a new one.</span>
        </div>
        <button v-if="!token && expired" type="button" @click="askAgain">Ask for a new link</button>
        <button v-else @click="router.replace('/login')">Back to sign in</button>
      </template>
      <form v-else-if="!token" @submit.prevent="ask">
        <h1>Forgot your password</h1>
        <p class="hint">Type the email you sign in with. If it is confirmed on your account, a link to set a new
          password arrives in a minute or two. It works once, for 10 minutes.</p>
        <label for="em">Email</label>
        <input id="em" v-model="email" type="email" autocomplete="username" required />
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <button :disabled="busy">{{ busy ? 'Sending...' : 'Send the link' }}</button>
        <p class="hint small">No email, or the address was never confirmed? An owner can give you a temporary
          password from Team; you choose your own the first time you sign in with it.</p>
        <RouterLink to="/login" class="back">Back to sign in</RouterLink>
      </form>
      <div v-else-if="link.state === 'checking'" class="checking">
        <h1>Checking the link</h1>
        <p class="hint">One moment.</p>
      </div>
      <div v-else-if="link.state === 'unusable'">
        <h1>This link cannot be used</h1>
        <p>{{ link.reason }}</p>
        <button type="button" @click="askAgain">Ask for a new link</button>
        <RouterLink to="/login" class="back">Back to sign in</RouterLink>
      </div>
      <form v-else @submit.prevent="reset">
        <h1>Choose a new password</h1>
        <p v-if="link.email" class="hint">For the account {{ link.email }}.</p>
        <div v-if="deadline" class="timer" :class="{ low: secondsLeft <= 60 }">
          <span class="label">This link stops working in</span>
          <span class="time" role="timer" :aria-label="`${clock} left`">{{ clock }}</span>
        </div>
        <label for="np">New password</label>
        <input id="np" v-model="next" :type="show ? 'text' : 'password'" autocomplete="new-password" required />
        <label for="np2">The same again</label>
        <input id="np2" v-model="again" :type="show ? 'text' : 'password'" autocomplete="new-password" required />
        <label class="toggle"><input v-model="show" type="checkbox" /> Show the passwords</label>
        <p class="hint">At least 10 characters. Not your name or email, and not one you use elsewhere.</p>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <button :disabled="busy">{{ busy ? 'Saving...' : 'Save the new password' }}</button>
      </form>
    </div>
  </main>
</template>

<style scoped>
.screen { min-height: 100vh; display: grid; place-items: center; padding: 1.5rem 1rem; background: radial-gradient(circle at 18% 12%, var(--leaf) 0, transparent 46%), var(--cream); }
.card { width: min(420px, 100%); background: var(--paper); color: var(--ink); border: 1px solid var(--line); border-radius: 20px; padding: 1.75rem; display: grid; gap: 0.45rem; box-shadow: var(--shadow); }
form { display: grid; gap: .45rem; }
.logo { width: 156px; height: auto; margin-bottom: .2rem; box-sizing: border-box; background: #F7F5EF; padding: 6px 8px; border-radius: 12px; }
h1 { font-size: 1.5rem; font-weight: 900; margin: .2rem 0 0; color: var(--brown); letter-spacing: -.02em; }
label { font-weight: 700; font-size: 0.9rem; color: var(--ink); margin-top: .3rem; }
input { min-height: 46px; padding: 0.6rem 0.8rem; border-radius: 10px; border: 1.5px solid var(--line); background: var(--paper); color: var(--ink); font: inherit; }
button { min-height: 48px; margin-top: 0.7rem; border: 0; border-radius: 999px; background: var(--green); color: var(--green-ink); font-weight: 700; font-size: 1rem; cursor: pointer; }
button[disabled] { opacity: .6; }
.hint { color: var(--muted); font-size: .9rem; margin: 0; }
.error { color: var(--danger); font-weight: 600; margin: 0; }
.small { font-size: .82rem; }
.toggle { display: flex; align-items: center; gap: .5rem; font-weight: 600; }
.toggle input { min-height: auto; width: 18px; height: 18px; }
.timer { display: flex; align-items: center; justify-content: space-between; gap: .75rem; margin-top: .5rem;
  padding: .6rem .85rem; border-radius: 12px; border: 1.5px solid var(--line); background: var(--leaf-soft); }
.timer .label { font-weight: 600; font-size: .9rem; color: var(--ink); }
.timer .time { font-family: var(--display); font-weight: 800; font-size: 1.35rem; font-variant-numeric: tabular-nums;
  color: var(--green-deep); min-width: 4ch; text-align: right; }
.timer.low { border-color: var(--danger); }
.timer.low .time { color: var(--danger); }
.timer.over { border-color: var(--danger); }
.timer.over .label { color: var(--danger); }
.back { text-align: center; margin-top: .5rem; color: var(--green-deep); font-weight: 700; font-size: .9rem; }
</style>
