<!--
  Forgot password: ask for the registered email, then "Check your inbox".

  The server gives the same answer whether or not the address has an
  account (so this page cannot be used to find out who works here), and a
  link only goes to the address saved on an active account. So this page
  never says a link exists and never counts one down: the only clock is the
  wait before another request may be made, which is the same for everyone
  and comes from the server.
-->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { api, ApiError } from '../services/api'
import Icon from '../components/Icon.vue'
import AuthLayout from '../components/auth/AuthLayout.vue'
import { useRoute } from 'vue-router'
import { device } from '../services/offlineDevice'

// Staff without email (1.40.0): the request goes to the managers, who check
// who it is and give a one-time access code or reset the PIN. The answer
// is the same whatever was typed.
const route = useRoute()
const helpWhat = ref<'password' | 'pin'>(route.query.what === 'pin' ? 'pin' : 'password')
const helpOpen = ref(route.query.what === 'pin')
const helpAccount = ref('')
const helpBusy = ref(false)
const helpDone = ref('')
async function askManager() {
  if (!helpAccount.value.trim()) return
  helpBusy.value = true
  try {
    const r = await api.post<{ message: string }>('/auth/help', {
      account: helpAccount.value.trim(), what: helpWhat.value, device_id: device.value?.id ?? '',
    })
    helpDone.value = r.message
  } catch (e) {
    helpDone.value = e instanceof ApiError && e.status !== 0 ? e.message
      : 'The server cannot be reached right now. Ask your manager in person.'
  } finally {
    helpBusy.value = false
  }
}

const email = ref('')
const touched = ref(false)
const busy = ref(false)
const error = ref('')
const sent = ref(false)
const linkMinutes = ref(5)
const wait = ref(0)
const resentNote = ref('')
let timer: number | undefined

const valid = computed(() => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.value.trim()))
const showBad = computed(() => touched.value && !!email.value && !valid.value)
// "j***@gmail.com": enough to recognise a typo, nothing to harvest.
const masked = computed(() => {
  const [name, domain] = email.value.trim().split('@')
  return domain ? `${name.slice(0, 1)}***@${domain}` : ''
})

function startWait(seconds: number) {
  wait.value = seconds
  window.clearInterval(timer)
  timer = window.setInterval(() => {
    wait.value = Math.max(0, wait.value - 1)
    if (!wait.value) window.clearInterval(timer)
  }, 1000)
}
onBeforeUnmount(() => window.clearInterval(timer))

async function request(again = false) {
  touched.value = true
  error.value = ''
  resentNote.value = ''
  if (!valid.value) return
  busy.value = true
  try {
    const r = await api.post<{ message: string; link_minutes?: number; resend_after_seconds?: number }>(
      '/auth/password/forgot', { email: email.value.trim() })
    linkMinutes.value = r.link_minutes ?? 5
    startWait(r.resend_after_seconds ?? 60)
    sent.value = true
    if (again) resentNote.value = 'Request sent again. Only the newest link works.'
    await nextTick()
    document.getElementById('auth-title')?.focus()
  } catch (e) {
    if (e instanceof ApiError && e.status === 429) {
      error.value = 'Too many requests from this device. Wait a minute, then try again.'
      startWait(60)
    } else if (e instanceof ApiError && (e.status === 0 || e.status >= 502)) {
      error.value = 'The server cannot be reached right now. Check your connection and try again.'
    } else {
      error.value = e instanceof ApiError ? e.message : 'Something went wrong. Try again.'
    }
  } finally {
    busy.value = false
  }
}

function changeEmail() {
  sent.value = false
  error.value = ''
  resentNote.value = ''
  window.setTimeout(() => document.getElementById('em')?.focus(), 0)
}
</script>

<template>
  <AuthLayout v-if="!sent" title="Forgot your password?"
              lead="Enter your registered email address to request a secure password reset link."
              :back="{ to: '/login', label: 'Sign in' }">
    <form novalidate @submit.prevent="request()">
      <div class="field">
        <label for="em">Email address</label>
        <input id="em" v-model="email" class="in" type="email" inputmode="email" autocomplete="username"
               autocapitalize="off" spellcheck="false" required :aria-invalid="showBad ? 'true' : undefined"
               aria-describedby="em-msg" @blur="touched = true" />
        <p v-if="showBad" id="em-msg" class="field-msg">Enter an email address like name@example.com.</p>
      </div>
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy || !email || wait > 0">
        <span v-if="busy" class="spinner" aria-hidden="true" />
        {{ busy ? 'Sending…' : wait > 0 ? `Try again in ${wait} s` : 'Send reset link' }}
      </button>
      <RouterLink to="/login" class="secondary">Back to sign in</RouterLink>
    </form>
    <details class="help" :open="helpOpen">
      <summary>No email, or forgot your PIN?</summary>
      <p class="muted-note">Your manager can reset it once they have checked it is you. Type your username or staff
        number and we will let them know.</p>
      <form v-if="!helpDone" class="help-form" novalidate @submit.prevent="askManager">
        <label class="field">Username or staff number
          <input v-model="helpAccount" class="in" type="text" autocomplete="username" autocapitalize="off" spellcheck="false" />
        </label>
        <label class="field">I forgot my
          <select v-model="helpWhat" class="in">
            <option value="password">password</option>
            <option value="pin">PIN</option>
          </select>
        </label>
        <button class="secondary" :disabled="helpBusy || !helpAccount.trim()">
          {{ helpBusy ? 'Sending…' : 'Tell my manager' }}
        </button>
      </form>
      <p v-else class="alert info" role="status"><Icon name="check" :size="18" /><span>{{ helpDone }}</span></p>
      <ul>
        <li>An email link only goes to the address saved on your account, never to another one.</li>
        <li>No longer have that mailbox: ask an owner. They confirm who you are and give you a one-time access code.</li>
      </ul>
    </details>
  </AuthLayout>

  <AuthLayout v-else title="Check your inbox" icon="mail"
              lead="If the email address is registered and eligible for recovery, you will receive a secure password reset link."
              :back="{ to: '/login', label: 'Sign in' }">
    <p class="sent-to">Request sent for <b>{{ masked }}</b></p>
    <p class="muted-note">A link works once, for {{ linkMinutes }} minutes. Requesting another one replaces the earlier link.</p>
    <p v-if="resentNote" class="alert info" role="status"><Icon name="check" :size="18" /><span>{{ resentNote }}</span></p>
    <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
    <button type="button" class="primary" :disabled="busy || wait > 0" @click="request(true)">
      <span v-if="busy" class="spinner" aria-hidden="true" />
      {{ busy ? 'Sending…' : wait > 0 ? `Resend link in ${wait} s` : 'Resend reset link' }}
    </button>
    <button type="button" class="secondary" @click="changeEmail">Change email address</button>
    <RouterLink to="/login" class="secondary">Back to sign in</RouterLink>
    <details class="help" open>
      <summary>Didn't receive an email?</summary>
      <ul>
        <li>Check your spam, junk or promotions folder.</li>
        <li>Confirm the address above is the one registered on your account.</li>
        <li>Request another link after the wait above. If nothing arrives, ask an owner for a temporary password.</li>
      </ul>
    </details>
  </AuthLayout>
</template>

<style scoped>
.sent-to { margin: 0; padding: .6rem .8rem; border-radius: 10px; background: var(--leaf-soft); color: var(--green-deep); font-size: .95rem; overflow-wrap: anywhere; }
</style>
