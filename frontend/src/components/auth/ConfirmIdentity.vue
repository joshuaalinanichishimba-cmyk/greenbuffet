<!--
  "Confirm that it is you" (1.49.0). Shown when the server asks for a fresh
  check before a sensitive change. Quick sign-in (fingerprint, Face ID or
  device PIN) if set up on this account; otherwise the password and, for
  management accounts, a code sent to the registered email. The server checks
  everything; this dialog only collects it. Nothing typed here is kept.
-->
<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ApiError, api } from '../../services/api'
import { confirmAsk, confirmDone } from '../../services/confirm'
import { passkeysPossible, useOwnPasskey } from '../../services/staffAuth'
import { session } from '../../stores/session'
import Icon from '../Icon.vue'

const step = ref<'choose' | 'password' | 'code'>('choose')
const password = ref('')
const code = ref('')
const ticket = ref('')
const sentTo = ref('')
const error = ref('')
const busy = ref(false)
const box = ref<HTMLInputElement | null>(null)
const canQuick = computed(() => passkeysPossible() && !!session.user.value?.passkeys)

watch(confirmAsk, async (ask) => {
  if (!ask) return
  step.value = canQuick.value ? 'choose' : 'password'
  password.value = code.value = ticket.value = error.value = ''
  await nextTick()
  box.value?.focus()
})

function message(e: unknown, fallback: string) {
  if (e instanceof ApiError) return e.status === 0 ? 'The server cannot be reached. Try again when connected.' : e.message
  return e instanceof Error ? e.message : fallback
}

async function quick() {
  busy.value = true
  error.value = ''
  try {
    if (await useOwnPasskey('confirm')) confirmDone(true)
    else {
      step.value = 'password'
      error.value = 'Quick sign-in is not set up on your account. Use your password.'
    }
  } catch (e) {
    error.value = message(e, 'Quick sign-in did not work. Use your password instead.')
  } finally {
    busy.value = false
  }
}

async function withPassword() {
  if (!password.value) return
  busy.value = true
  error.value = ''
  try {
    const r = await api.post<{ ok?: boolean; needs_code?: boolean; ticket?: string; sent_to?: string }>(
      '/auth/confirm/password', { password: password.value })
    password.value = ''
    if (r.needs_code) {
      ticket.value = r.ticket ?? ''
      sentTo.value = r.sent_to ?? ''
      step.value = 'code'
      await nextTick()
      box.value?.focus()
    } else confirmDone(true)
  } catch (e) {
    password.value = ''
    error.value = message(e, 'That could not be checked.')
  } finally {
    busy.value = false
  }
}

async function withCode() {
  const digits = code.value.replace(/\D/g, '')
  if (digits.length < 6) return
  busy.value = true
  error.value = ''
  try {
    await api.post('/auth/confirm/code', { ticket: ticket.value, code: digits })
    confirmDone(true)
  } catch (e) {
    code.value = ''
    error.value = message(e, 'That code could not be checked.')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="confirmAsk" class="veil" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
    <div class="card">
      <Icon name="lock" :size="28" />
      <h2 id="confirm-title">Confirm that it is you</h2>
      <p class="muted">{{ confirmAsk.message }}</p>

      <template v-if="step === 'choose'">
        <button type="button" class="btn btn-primary btn-block" :disabled="busy" @click="quick">
          Use fingerprint, Face ID or device PIN
        </button>
        <button type="button" class="btn btn-ghost btn-block" :disabled="busy" @click="step = 'password'; error = ''">
          Use my password instead
        </button>
      </template>

      <form v-else-if="step === 'password'" class="form" @submit.prevent="withPassword">
        <label for="confirm-pw">Your password</label>
        <input id="confirm-pw" ref="box" v-model="password" class="input" type="password" autocomplete="current-password" :disabled="busy" />
        <button class="btn btn-primary btn-block" :disabled="busy || !password">{{ busy ? 'Checking…' : 'Continue' }}</button>
        <button v-if="canQuick" type="button" class="btn btn-ghost btn-block" :disabled="busy" @click="step = 'choose'; error = ''">
          Use fingerprint, Face ID or device PIN
        </button>
      </form>

      <form v-else class="form" @submit.prevent="withCode">
        <label for="confirm-code">Six-digit code sent to {{ sentTo || 'your email' }}</label>
        <input id="confirm-code" ref="box" v-model="code" class="input code" inputmode="numeric" autocomplete="one-time-code"
               maxlength="11" placeholder="123456" :disabled="busy" />
        <button class="btn btn-primary btn-block" :disabled="busy || code.replace(/\D/g, '').length < 6">{{ busy ? 'Checking…' : 'Confirm' }}</button>
      </form>

      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <button type="button" class="btn btn-ghost btn-block" :disabled="busy" @click="confirmDone(false)">Cancel</button>
      <p class="muted small">This keeps important changes safe if someone else gets to your screen. It lasts a few minutes.</p>
    </div>
  </div>
</template>

<style scoped>
.veil { position: fixed; inset: 0; z-index: 260; display: grid; place-items: center; padding: 16px;
  background: color-mix(in srgb, var(--forest) 70%, transparent); backdrop-filter: blur(4px); }
.card { width: min(400px, 100%); background: var(--paper); border-radius: 18px; padding: 1.6rem 1.4rem 1.3rem;
  display: grid; gap: .7rem; justify-items: center; text-align: center; box-shadow: var(--shadow); color: var(--ink); }
.card :deep(svg) { color: var(--green-deep); }
h2 { font-size: 1.25rem; margin: 0; }
.form { display: grid; gap: .6rem; width: 100%; text-align: left; }
.form label { font-weight: 600; font-size: .92rem; }
.card .input, .card .btn { width: 100%; }
.code { letter-spacing: .3em; font-weight: 800; text-align: center; font-size: 1.2rem; }
.error { color: var(--danger); font-weight: 600; margin: 0; }
</style>
