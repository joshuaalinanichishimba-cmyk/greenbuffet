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
const totalSeconds = ref(0)
const share = computed(() => (totalSeconds.value ? Math.min(100, (secondsLeft.value / totalSeconds.value) * 100) : 0))
const clock = computed(() => `${Math.floor(secondsLeft.value / 60)}:${String(secondsLeft.value % 60).padStart(2, '0')}`)

function startCountdown(seconds: number) {
  deadline.value = Date.now() + seconds * 1000
  totalSeconds.value = seconds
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
  <AuthLayout v-if="done" title="Your password is changed" icon="check"
              lead="You can sign in with your new password now.">
    <ol class="steps" aria-label="Progress"><li class="ok">Link checked</li><li class="ok">New password</li><li class="ok on">Done</li></ol>
    <ul class="done-list">
      <li><Icon name="check" :size="18" /> Your new password is saved.</li>
      <li><Icon name="logout" :size="18" /> Every device that was signed in has been signed out, for your safety.</li>
      <li><Icon name="mail" :size="18" /> A notice was sent to your email. If you did not do this, tell an owner at once.</li>
    </ul>
    <button type="button" class="primary" @click="router.replace('/login')">Sign in now <Icon name="arrowRight" :size="18" /></button>
  </AuthLayout>

  <AuthLayout v-else-if="link.state === 'checking'" title="Checking your link" lead="This takes a moment.">
    <ol class="steps" aria-label="Progress"><li class="on">Link checked</li><li>New password</li><li>Done</li></ol>
    <div class="checking" role="status"><span class="spinner" aria-hidden="true" /> Making sure the link is still valid…</div>
  </AuthLayout>

  <AuthLayout v-else-if="link.state === 'unusable'" title="This link can no longer be used" icon="alert"
              :lead="link.reason || 'The link is not valid.'" :back="{ to: '/login', label: 'Sign in' }">
    <div class="why">
      <b>Why this happens</b>
      <ul>
        <li>Each link works <b>once</b>, and only for a few minutes.</li>
        <li>Asking for a new link switches off the older ones: use the <b>newest</b> email.</li>
        <li>Some email apps open links in advance; if so, request a new one and open it yourself.</li>
      </ul>
    </div>
    <RouterLink to="/forgot-password" class="primary"><Icon name="mail" :size="18" /> Send me a new link</RouterLink>
    <RouterLink to="/login" class="secondary">Back to sign in</RouterLink>
  </AuthLayout>

  <AuthLayout v-else title="Create a new password" icon="lock"
              lead="Choose a password you have not used before. You will use it to sign in from now on."
              :back="{ to: '/login', label: 'Sign in' }">
    <ol class="steps" aria-label="Progress"><li class="ok">Link checked</li><li class="on">New password</li><li>Done</li></ol>
    <div v-if="link.email" class="account">
      <span class="badge" aria-hidden="true"><Icon name="user" :size="18" /></span>
      <div><small>Resetting the password for</small><b>{{ link.email }}</b></div>
    </div>
    <div v-if="deadline" class="timer" :class="{ low: secondsLeft <= 60 }" role="timer" :aria-label="`${clock} left to use this link`">
      <div class="timer-row"><span>Time left to use this link</span><b>{{ clock }}</b></div>
      <div class="bar"><span :style="{ width: `${share}%` }" /></div>
    </div>
    <form novalidate @submit.prevent="reset">
      <PasswordInput id="np" v-model="next" label="New password" autocomplete="new-password" describedby="rules" />
      <PasswordInput id="np2" v-model="again" label="Type it again" autocomplete="new-password"
                     :invalid="!!again && again !== next" describedby="rules" />
      <PasswordRules id="rules" v-model:valid="ok" :password="next" :confirm="again" />
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy || !next || !again">
        <span v-if="busy" class="spinner" aria-hidden="true" />{{ busy ? 'Saving your password…' : 'Save new password' }}
      </button>
    </form>
    <details class="help">
      <summary>Tips for a strong password</summary>
      <ul>
        <li>Use a short sentence or three unrelated words, e.g. <i>mango-taxi-river</i>.</li>
        <li>Do not reuse a password from another site or app.</li>
        <li>Nobody at The Green Buffet will ever ask you for it.</li>
      </ul>
    </details>
  </AuthLayout>
</template>

<style scoped>
.steps { list-style: none; margin: .1rem 0 .2rem; padding: 0; display: grid; grid-template-columns: repeat(3, 1fr); gap: .35rem;
  counter-reset: step; }
.steps li { counter-increment: step; position: relative; padding-top: .55rem; font-size: .75rem; font-weight: 600; color: var(--muted);
  border-top: 4px solid var(--line); border-radius: 2px; }
.steps li::before { content: counter(step) ". "; }
.steps li.ok { border-top-color: var(--green); color: var(--green-deep); }
.steps li.on { border-top-color: var(--green); color: var(--ink); font-weight: 800; }
.account { display: flex; align-items: center; gap: .7rem; padding: .65rem .8rem; border: 1px solid var(--line); border-radius: 12px;
  background: var(--cream); min-width: 0; }
.account .badge { flex: none; width: 36px; height: 36px; border-radius: 50%; display: grid; place-items: center;
  background: var(--leaf-soft); color: var(--green-deep); }
.account div { display: grid; min-width: 0; }
.account small { color: var(--muted); font-size: .78rem; }
.account b { overflow-wrap: anywhere; font-size: .95rem; }
.timer { display: grid; gap: .4rem; padding: .6rem .8rem; border-radius: 12px; background: var(--leaf-soft); }
.timer-row { display: flex; justify-content: space-between; align-items: baseline; gap: .75rem; font-size: .86rem; color: var(--green-deep); }
.timer b { font-variant-numeric: tabular-nums; font-size: 1.15rem; }
.bar { height: 5px; border-radius: 99px; background: color-mix(in srgb, var(--green) 18%, transparent); overflow: hidden; }
.bar span { display: block; height: 100%; background: var(--green); border-radius: inherit; transition: width 1s linear; }
.timer.low { background: color-mix(in srgb, var(--danger) 10%, var(--paper)); }
.timer.low .timer-row { color: var(--danger); }
.timer.low .bar span { background: var(--danger); }
.checking { display: flex; align-items: center; gap: .6rem; padding: .9rem; border-radius: 12px; background: var(--cream);
  color: var(--muted); font-size: .92rem; }
.why { padding: .75rem .9rem; border-radius: 12px; background: var(--cream); border: 1px solid var(--line); font-size: .88rem; }
.why ul { margin: .35rem 0 0; padding-left: 1.1rem; display: grid; gap: .3rem; color: var(--muted); }
.done-list { list-style: none; margin: 0; padding: 0; display: grid; gap: .55rem; }
.done-list li { display: flex; gap: .6rem; align-items: flex-start; padding: .6rem .75rem; border-radius: 12px; background: var(--cream);
  font-size: .9rem; line-height: 1.4; }
.done-list li :deep(svg) { flex: none; color: var(--green-deep); margin-top: .1rem; }
.checking .spinner, button .spinner { width: 16px; height: 16px; border-radius: 50%; border: 2px solid currentColor;
  border-right-color: transparent; animation: rp-spin .8s linear infinite; flex: none; }
@keyframes rp-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .bar span { transition: none; } .spinner { animation-duration: 2s; } }
</style>
