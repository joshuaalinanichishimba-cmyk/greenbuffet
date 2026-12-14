<!--
  First sign-in, or a reset, with an access code (1.40.0): /activate

  For staff without email. A manager gives the person a one-time code (it
  works once, for 24 hours). The person types their username or staff
  number, the code, and chooses their own password, and a six-digit PIN if
  their role uses one. Nobody else ever sees the password or PIN. The server
  checks everything (staffauth.activate) and signs them in.
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, api, type LoginResult } from '../services/api'
import { session } from '../stores/session'
import { landingPage } from '../services/preferences'
import Icon from '../components/Icon.vue'
import AuthLayout from '../components/auth/AuthLayout.vue'
import PasswordInput from '../components/auth/PasswordInput.vue'
import PasswordRules from '../components/auth/PasswordRules.vue'
import { useUnsavedChanges } from '../services/unsaved'

const router = useRouter()
const account = ref('')
const code = ref('')
const next = ref('')
const again = ref('')
const ok = ref(false)
const pin = ref('')
const pin2 = ref('')
const busy = ref(false)
const error = ref('')
// An owner invitation link (1.41.0) carries the address and code after "#",
// which browsers never send to a server. Read once, then wiped from the
// address bar so it is not left in history.
const invited = ref(false)
const staffLink = ref(false)
{
  const h = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  if (h.get('code')) {
    account.value = h.get('account') || ''
    code.value = h.get('code') || ''
    staffLink.value = h.get('staff') === '1'
    invited.value = !staffLink.value
    history.replaceState(history.state, '', window.location.pathname)
  }
}

useUnsavedChanges(() => next.value + again.value + pin.value)

const pinNote = computed(() => {
  if (!pin.value && !pin2.value) return ''
  if (!/^\d{6}$/.test(pin.value)) return 'Your PIN must be exactly 6 digits.'
  if (pin.value !== pin2.value) return 'The two PINs do not match.'
  return ''
})

async function submit() {
  if (busy.value) return
  error.value = ''
  if (!account.value.trim() || code.value.trim().length < 6) {
    error.value = 'Type your username or staff number and the code or temporary password your manager gave you.'
    return
  }
  if (!ok.value) {
    error.value = 'Choose a password that meets every rule below.'
    return
  }
  if (pinNote.value) {
    error.value = pinNote.value
    return
  }
  busy.value = true
  try {
    const result = await api.post<LoginResult>('/auth/activate', {
      account: account.value.trim(), code: code.value.trim(), new_password: next.value,
      ...(pin.value ? { pin: pin.value } : {}),
    })
    next.value = again.value = pin.value = pin2.value = ''
    session.accept(result)
    router.replace(landingPage(session.can))
  } catch (e) {
    error.value = e instanceof ApiError
      ? (e.status === 0 ? 'The server cannot be reached right now. Try again in a moment.' : e.message)
      : 'That did not work. Try again.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AuthLayout title="Set up your account" icon="check"
              :lead="staffLink ? 'Your employee account and access code are filled in. Choose your own password.' : invited ? 'Your invitation is filled in below. Choose your own password: nobody else will ever know it.'
                : 'Use the one-time access code your manager gave you, then choose your own password.'"
              :back="{ to: '/login', label: 'Back to sign in' }">
    <form novalidate @submit.prevent="submit">
      <div class="field">
        <label for="account">{{ invited ? 'Email address' : 'Username, staff number or email' }}</label>
        <input id="account" v-model="account" class="in" type="text" autocomplete="username" autocapitalize="off"
               spellcheck="false" :readonly="staffLink || invited" required />
      </div>
      <div class="field">
        <label for="code">Access code or temporary password</label>
        <input id="code" v-model="code" class="in code" type="text" autocomplete="one-time-code" autocapitalize="off" autocorrect="off"
               spellcheck="false" :readonly="staffLink || invited" placeholder="ABCDE-FGH23" required />
        <p class="muted-note">Type it exactly as given: access codes are not case-sensitive, temporary passwords are. Use the latest one issued for your account; a new one cancels the old one. If you already set your password, go back to sign in.</p>
      </div>
      <PasswordInput id="new" v-model="next" label="Choose a password" autocomplete="new-password" describedby="rules" />
      <PasswordInput id="con" v-model="again" label="Type it again" autocomplete="new-password"
                     :invalid="!!again && again !== next" describedby="rules" />
      <PasswordRules id="rules" v-model:valid="ok" :password="next" :confirm="again" :name="account" />

      <fieldset v-if="!invited" class="pin-set">
        <legend>Staff PIN <span class="muted">(cashier and kitchen staff, optional)</span></legend>
        <p class="muted-note">Six digits, for signing in quickly on the restaurant’s approved tills. Not 123456,
          000000 or the same digit six times. Keep it to yourself.</p>
        <div class="pins">
          <label class="field">PIN
            <input v-model="pin" class="in" type="password" inputmode="numeric" autocomplete="off" maxlength="6" />
          </label>
          <label class="field">PIN again
            <input v-model="pin2" class="in" type="password" inputmode="numeric" autocomplete="off" maxlength="6" />
          </label>
        </div>
        <p v-if="pinNote" class="field-msg">{{ pinNote }}</p>
      </fieldset>

      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy">
        <span v-if="busy" class="spinner" aria-hidden="true" />{{ busy ? 'Setting up…' : 'Save and sign in' }}
      </button>
    </form>
  </AuthLayout>
</template>

<style scoped>
.pin-set { border: 1px solid var(--line); border-radius: 12px; padding: 0.75rem 0.9rem; margin: 0.75rem 0; }
.pin-set legend { font-weight: 600; padding: 0 0.3rem; }
.pins { display: grid; grid-template-columns: 1fr 1fr; gap: 0.6rem; }
.code { letter-spacing: 0.08em; }
</style>
