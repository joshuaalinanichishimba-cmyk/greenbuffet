<!--
  The page an emailed reset link opens: /reset-password#token=...

  The part after the # never leaves the browser, so the token is never
  written in a server log. The page takes the token, removes it from the
  address bar and history, asks the server whether the link can still be
  used, and only then asks for the new password. Nobody is asked for the
  password they forgot. The link works once, for a few minutes; using it
  ends every session, cancels any other open link, emails a notice and is
  recorded (auth.reset). The countdown here is of a real, checked link, from
  the seconds the server gave, so a phone with the wrong time still shows
  the right figure.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, api } from '../services/api'
import Icon from '../components/Icon.vue'
import AuthLayout from '../components/auth/AuthLayout.vue'
import PasswordInput from '../components/auth/PasswordInput.vue'
import PasswordRules from '../components/auth/PasswordRules.vue'
import { useUnsavedChanges } from '../services/unsaved'

const route = useRoute()
const router = useRouter()
const token = ref('')
const next = ref('')
const again = ref('')
const ok = ref(false)
const busy = ref(false)
const error = ref('')
const done = ref(false)
const link = ref<{ state: 'checking' | 'usable' | 'unusable'; reason?: string; email?: string }>({ state: 'checking' })

useUnsavedChanges(() => (done.value ? '' : next.value + again.value))

const deadline = ref(0)
const nowMs = ref(Date.now())
let tick: number | undefined
const secondsLeft = computed(() => Math.max(0, Math.ceil((deadline.value - nowMs.value) / 1000)))
const clock = computed(() => `${Math.floor(secondsLeft.value / 60)}:${String(secondsLeft.value % 60).padStart(2, '0')}`)

function startCountdown(seconds: number) {
  deadline.value = Date.now() + seconds * 1000
  nowMs.value = Date.now()
  window.clearInterval(tick)
  tick = window.setInterval(() => {
    nowMs.value = Date.now()
    if (secondsLeft.value === 0) {
      window.clearInterval(tick)
      if (link.value.state === 'usable' && !done.value) {
        link.value = { state: 'unusable', reason: 'This link has expired.' }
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
  if (!token.value) {
    // No link: this is the "forgot" request, which has its own page.
    router.replace('/forgot-password')
    return
  }
  window.history.replaceState(null, '', '/reset-password')
  try {
    const r = await api.post<{ usable: boolean; reason?: string; email?: string; seconds_left?: number }>(
      '/auth/password/reset/check', { token: token.value })
    link.value = r.usable ? { state: 'usable', email: r.email } : { state: 'unusable', reason: r.reason }
    if (r.usable && r.seconds_left !== undefined) startCountdown(r.seconds_left)
  } catch (e) {
    link.value = { state: 'unusable', reason: e instanceof ApiError && e.status !== 0 ? e.message
      : 'The link could not be checked because the server cannot be reached. Try again in a moment.' }
  }
})

async function reset() {
  error.value = ''
  if (!ok.value) {
    error.value = next.value !== again.value ? 'The two passwords do not match.' : 'The new password does not meet every requirement yet.'
    return
  }
  busy.value = true
  try {
    await api.post('/auth/password/reset', { token: token.value, new_password: next.value })
    done.value = true
    window.clearInterval(tick)
    next.value = ''
    again.value = ''
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Something went wrong. Try again.'
    if (e instanceof ApiError && /expired|used|newer|not valid/i.test(e.message)) {
      link.value = { state: 'unusable', reason: e.message }
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AuthLayout v-if="done" title="Password reset" icon="check"
              lead="Your password has been changed. Every device that was signed in has been signed out, and a notice has been sent to your email.">
    <button type="button" class="primary" @click="router.replace('/login')">Sign in with your new password</button>
  </AuthLayout>

  <AuthLayout v-else-if="link.state === 'checking'" title="Checking your link" lead="One moment.">
    <p class="muted-note" role="status"><span class="spinner" aria-hidden="true" /> Checking that the link can still be used…</p>
  </AuthLayout>

  <AuthLayout v-else-if="link.state === 'unusable'" title="This link can't be used" icon="alert"
              :lead="link.reason || 'The link is not valid.'" :back="{ to: '/login', label: 'Sign in' }">
    <p class="muted-note">Reset links work once, for a few minutes, and only the newest one works. Request a new link and
      use it straight away.</p>
    <RouterLink to="/forgot-password" class="primary">Request a new link</RouterLink>
    <RouterLink to="/login" class="secondary">Back to sign in</RouterLink>
  </AuthLayout>

  <AuthLayout v-else title="Choose a new password"
              :lead="link.email ? `For the account ${link.email}.` : undefined" :back="{ to: '/login', label: 'Sign in' }">
    <p v-if="deadline" class="timer" :class="{ low: secondsLeft <= 60 }" role="timer" :aria-label="`${clock} left to use this link`">
      <span>This link works for another</span><b>{{ clock }}</b>
    </p>
    <form novalidate @submit.prevent="reset">
      <PasswordInput id="np" v-model="next" label="New password" autocomplete="new-password" describedby="rules" />
      <PasswordInput id="np2" v-model="again" label="Confirm new password" autocomplete="new-password"
                     :invalid="!!again && again !== next" describedby="rules" />
      <PasswordRules id="rules" v-model:valid="ok" :password="next" :confirm="again" />
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy || !next || !again">
        <span v-if="busy" class="spinner" aria-hidden="true" />{{ busy ? 'Saving…' : 'Reset password' }}
      </button>
    </form>
  </AuthLayout>
</template>

<style scoped>
.timer { margin: 0; display: flex; align-items: center; justify-content: space-between; gap: .75rem; padding: .55rem .8rem;
  border-radius: 10px; border: 1.5px solid var(--line); background: var(--leaf-soft); font-size: .9rem; }
.timer b { font-variant-numeric: tabular-nums; font-size: 1.15rem; color: var(--green-deep); }
.timer.low { border-color: var(--danger); }
.timer.low b { color: var(--danger); }
.muted-note .spinner { display: inline-block; vertical-align: -3px; margin-right: .35rem; }
</style>
