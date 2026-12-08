<!--
  Changing your own email address, in four clear steps:

  1. The current address, whether it is confirmed, and a Change button.
  2. The new address twice, and your password.
  3. A code sent to each address: the current one (when confirmed) and the
     new one. Each code has its own expiry, resend and wait. Nothing changes
     until both are right; Cancel stops the change and both codes die.
  4. Done: both addresses are told, other devices are signed out, open reset
     links are cancelled, and the audit log records it (auth.change_email_confirm).

  Lost the old mailbox? That is not done here: an owner checks who you are
  and replaces it (Team, Email recovery), with the other owner approving for
  an owner account.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { api, ApiError } from '../../services/api'
import { session } from '../../stores/session'
import Icon from '../Icon.vue'
import PasswordInput from './PasswordInput.vue'
import { useUnsavedChanges } from '../../services/unsaved'

const props = defineProps<{ email: string; verified: boolean }>()
const emit = defineEmits<{ changed: [email: string] }>()

type Step = 'view' | 'enter' | 'verify' | 'done'
const step = ref<Step>('view')
const busy = ref(false)
const error = ref('')
const newEmail = ref('')
const again = ref('')
const password = ref('')
const touched = ref(false)
const group = ref('')
const needsOld = ref(false)
const maskedOld = ref('')
const maskedNew = ref('')
const oldCode = ref('')
const newCode = ref('')
const maxTries = ref(5)
const finalEmail = ref('')

// Leaving in the middle of a change asks first (the codes would be wasted).
useUnsavedChanges(() => (step.value === 'enter' ? [newEmail.value, again.value] : step.value === 'verify' ? group.value : ''),
  'Your email change is not finished. Leave and stop it?')

const valid = computed(() => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(newEmail.value.trim()))
const same = computed(() => newEmail.value.trim().toLowerCase() === again.value.trim().toLowerCase())
const problem = computed(() => {
  if (!touched.value) return ''
  if (!valid.value) return 'Enter an email address like name@example.com.'
  if (newEmail.value.trim().toLowerCase() === props.email.toLowerCase()) return 'That is already your email address.'
  if (again.value && !same.value) return 'The two addresses do not match.'
  return ''
})

// Per-side clocks: code expiry and the wait before another code.
const clocks = ref({ old: { left: 0, wait: 0 }, new: { left: 0, wait: 0 } })
let timer: number | undefined
function tick() {
  for (const k of ['old', 'new'] as const) {
    clocks.value[k].left = Math.max(0, clocks.value[k].left - 1)
    clocks.value[k].wait = Math.max(0, clocks.value[k].wait - 1)
  }
}
function startClocks(which: 'old' | 'new' | 'both', seconds: number, wait: number) {
  for (const k of ['old', 'new'] as const) if (which === 'both' || which === k) clocks.value[k] = { left: seconds, wait }
  window.clearInterval(timer)
  timer = window.setInterval(tick, 1000)
}
onBeforeUnmount(() => window.clearInterval(timer))
const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`

function explain(e: unknown, fallback: string) {
  error.value = e instanceof ApiError ? (e.status === 0 ? 'The server cannot be reached. Try again in a moment.' : e.message) : fallback
}

function begin() {
  error.value = ''
  newEmail.value = again.value = password.value = ''
  touched.value = false
  step.value = 'enter'
  window.setTimeout(() => document.getElementById('ec-new')?.focus(), 0)
}

async function sendCodes() {
  touched.value = true
  error.value = ''
  if (problem.value || !same.value || !password.value) {
    if (!password.value && !problem.value) error.value = 'Enter your password to continue.'
    return
  }
  busy.value = true
  try {
    const r = await api.post<{ group: string; needs_old: boolean; old: string; new: string; code_seconds?: number;
      resend_after_seconds?: number; max_tries?: number }>('/auth/email/change/start',
      { password: password.value, new_email: newEmail.value.trim() })
    group.value = r.group
    needsOld.value = r.needs_old
    maskedOld.value = r.old
    maskedNew.value = r.new
    maxTries.value = r.max_tries ?? 5
    oldCode.value = newCode.value = ''
    password.value = ''
    startClocks('both', r.code_seconds ?? 300, r.resend_after_seconds ?? 60)
    step.value = 'verify'
    window.setTimeout(() => document.getElementById(needsOld.value ? 'ec-old-code' : 'ec-new-code')?.focus(), 0)
  } catch (e) {
    explain(e, 'The codes could not be sent.')
  } finally {
    busy.value = false
  }
}

async function resend(which: 'old' | 'new') {
  error.value = ''
  busy.value = true
  try {
    const r = await api.post<{ code_seconds?: number; resend_after_seconds?: number }>('/auth/email/change/resend',
      { group: group.value, which })
    if (which === 'old') oldCode.value = ''
    else newCode.value = ''
    startClocks(which, r.code_seconds ?? 300, r.resend_after_seconds ?? 60)
  } catch (e) {
    explain(e, 'A new code could not be sent.')
  } finally {
    busy.value = false
  }
}

async function confirm() {
  error.value = ''
  busy.value = true
  try {
    const r = await api.post<{ email: string }>('/auth/email/change/confirm',
      { group: group.value, old_code: oldCode.value.replace(/\D/g, ''), new_code: newCode.value.replace(/\D/g, '') })
    finalEmail.value = r.email
    if (session.user.value) session.user.value = { ...session.user.value, email: r.email, email_verified: true }
    window.clearInterval(timer)
    step.value = 'done'
    emit('changed', r.email)
  } catch (e) {
    explain(e, 'Those codes could not be checked.')
    if (e instanceof ApiError && /start the change again|no longer open/i.test(e.message)) step.value = 'enter'
  } finally {
    busy.value = false
  }
}

async function cancel() {
  if (group.value && step.value === 'verify') {
    try {
      await api.post('/auth/email/change/cancel', { group: group.value, which: 'new' })
    } catch {
      /* the codes expire by themselves in minutes anyway */
    }
  }
  group.value = ''
  window.clearInterval(timer)
  error.value = ''
  step.value = 'view'
}
</script>

<template>
  <div class="ec">
    <!-- 1. current address -->
    <template v-if="step === 'view'">
      <div class="current">
        <Icon name="mail" :size="20" />
        <div><b>{{ email }}</b>
          <span class="pill" :class="verified ? '' : 'warn'">{{ verified ? 'Confirmed' : 'Not confirmed' }}</span></div>
      </div>
      <p class="muted small">Sign-in codes, password reset links and security notices go to this address{{ verified ? '' : ' once it is confirmed' }}.
        Changing it needs your password and a code sent to {{ verified ? 'both the current and the new address' : 'the new address' }}.</p>
      <button type="button" class="btn btn-outline btn-sm" @click="begin">Change email address</button>
      <p class="muted small">No longer able to open this mailbox? Ask an owner: they confirm who you are and replace it for you.</p>
    </template>

    <!-- 2. new address -->
    <form v-else-if="step === 'enter'" class="steps" novalidate @submit.prevent="sendCodes">
      <p class="step-label">Step 1 of 2 · New address</p>
      <label class="field" for="ec-new">New email address
        <input id="ec-new" v-model="newEmail" class="input" type="email" inputmode="email" autocomplete="email"
               autocapitalize="off" spellcheck="false" required :aria-invalid="!!problem || undefined" @blur="touched = true" /></label>
      <label class="field" for="ec-again">Confirm new email address
        <input id="ec-again" v-model="again" class="input" type="email" inputmode="email" autocomplete="off"
               autocapitalize="off" spellcheck="false" required :aria-invalid="(touched && !same) || undefined" @blur="touched = true" /></label>
      <p v-if="problem" class="err small" role="alert">{{ problem }}</p>
      <PasswordInput id="ec-pw" v-model="password" label="Your password" autocomplete="current-password" />
      <p v-if="error" class="err" role="alert">{{ error }}</p>
      <div class="row">
        <button class="btn btn-primary btn-sm" :disabled="busy">{{ busy ? 'Sending codes…' : 'Continue' }}</button>
        <button type="button" class="btn btn-ghost btn-sm" @click="cancel">Cancel</button>
      </div>
    </form>

    <!-- 3. verify both addresses -->
    <form v-else-if="step === 'verify'" class="steps" novalidate @submit.prevent="confirm">
      <p class="step-label">Step 2 of 2 · Confirm both addresses</p>
      <p class="muted small">Enter the six-digit code from each email. Your address does not change until both are right.
        After {{ maxTries }} wrong tries a code stops working.</p>

      <fieldset v-if="needsOld" class="code-box">
        <legend>Current address · {{ maskedOld }}</legend>
        <input id="ec-old-code" v-model="oldCode" class="input code" inputmode="numeric" autocomplete="one-time-code"
               maxlength="7" placeholder="123456" aria-describedby="ec-old-time" required />
        <p id="ec-old-time" class="muted small">
          <template v-if="clocks.old.left">Expires in {{ mmss(clocks.old.left) }}.</template>
          <b v-else>Expired: send a new code.</b>
          <button type="button" class="link small" :disabled="busy || clocks.old.wait > 0" @click="resend('old')">
            {{ clocks.old.wait > 0 ? `Resend in ${clocks.old.wait} s` : 'Resend code' }}</button></p>
      </fieldset>

      <fieldset class="code-box">
        <legend>New address · {{ maskedNew }}</legend>
        <input id="ec-new-code" v-model="newCode" class="input code" inputmode="numeric" autocomplete="one-time-code"
               maxlength="7" placeholder="123456" aria-describedby="ec-new-time" required />
        <p id="ec-new-time" class="muted small">
          <template v-if="clocks.new.left">Expires in {{ mmss(clocks.new.left) }}.</template>
          <b v-else>Expired: send a new code.</b>
          <button type="button" class="link small" :disabled="busy || clocks.new.wait > 0" @click="resend('new')">
            {{ clocks.new.wait > 0 ? `Resend in ${clocks.new.wait} s` : 'Resend code' }}</button></p>
      </fieldset>

      <p v-if="error" class="err" role="alert">{{ error }}</p>
      <div class="row">
        <button class="btn btn-primary btn-sm"
                :disabled="busy || newCode.replace(/\D/g, '').length !== 6 || (needsOld && oldCode.replace(/\D/g, '').length !== 6)">
          {{ busy ? 'Checking…' : 'Change my email' }}</button>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="step = 'enter'">Back</button>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="cancel">Cancel change</button>
      </div>
    </form>

    <!-- 4. done -->
    <div v-else class="steps">
      <p class="ok-msg" role="status"><Icon name="check" :size="18" /> Your email address is now <b>{{ finalEmail }}</b>.</p>
      <p class="muted small">Both addresses were told. Other devices were signed out and any open reset link was cancelled;
        this device stays signed in.</p>
      <button type="button" class="btn btn-outline btn-sm" @click="step = 'view'">Done</button>
    </div>
  </div>
</template>

<style scoped>
.ec { display: grid; gap: .6rem; }
.current { display: flex; gap: .6rem; align-items: center; }
.current b { overflow-wrap: anywhere; margin-right: .5rem; }
.steps { display: grid; gap: .6rem; max-width: 460px; }
.step-label { margin: 0; font-weight: 600; font-size: .85rem; color: var(--green-deep); }
.field { display: grid; gap: .3rem; font-weight: 600; font-size: .9rem; }
.code-box { border: 1px solid var(--line); border-radius: 12px; padding: .6rem .8rem .5rem; display: grid; gap: .35rem; margin: 0; }
.code-box legend { font-weight: 600; font-size: .9rem; padding: 0 .3rem; overflow-wrap: anywhere; }
.code { letter-spacing: .3em; font-weight: 800; font-size: 1.2rem; text-align: center; max-width: 12rem; }
.code-box p { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin: 0; }
.err { margin: 0; color: var(--danger); font-weight: 600; }
.ok-msg { margin: 0; display: flex; gap: .4rem; align-items: center; color: var(--green-deep); overflow-wrap: anywhere; }
.row { display: flex; flex-wrap: wrap; gap: .5rem; }
</style>
