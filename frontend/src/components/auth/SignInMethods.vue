<!--
  Profile → Security: my staff PIN and my passkeys (1.40.0).

  Both need my password again, so someone at an unattended screen cannot add
  a way into my account. A passkey uses this phone's or computer's own lock:
  the restaurant never receives a fingerprint, a face or the device's PIN.
  The page only offers what the server says this role may use, and only a
  passkey on a device that can make one.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError, api } from '../../services/api'
import { session } from '../../stores/session'
import { addPasskey, deviceCanUnlock, passkeysPossible } from '../../services/staffAuth'

interface Passkey { id: string; name: string; device: string; synced: boolean; created_at: string; last_used_at: string | null }

const user = computed(() => session.user.value)
const keys = ref<Passkey[]>([])
const canMake = ref(false)
const msg = ref('')
const err = ref('')
const busy = ref(false)
const pinForm = ref({ open: false, password: '', pin: '', again: '' })
const keyForm = ref({ open: false, password: '', name: '' })

async function refresh() {
  try {
    keys.value = await api.get<Passkey[]>('/auth/passkeys')
    const me = await api.me()
    session.update(me.user)
  } catch { /* shown as empty */ }
}
onMounted(async () => {
  canMake.value = passkeysPossible() && await deviceCanUnlock()
  if (user.value?.passkey_allowed) await refresh()
})

function fail(e: unknown, fallback: string) {
  err.value = e instanceof ApiError ? e.message : e instanceof Error ? e.message : fallback
}

async function savePin() {
  err.value = msg.value = ''
  const f = pinForm.value
  if (!/^\d{6}$/.test(f.pin)) return (err.value = 'Your PIN must be exactly 6 digits.')
  if (f.pin !== f.again) return (err.value = 'The two PINs do not match.')
  busy.value = true
  try {
    await api.post('/auth/pin', { password: f.password, pin: f.pin })
    pinForm.value = { open: false, password: '', pin: '', again: '' }
    msg.value = 'Your PIN is saved. Use it on the restaurant’s approved tills.'
    await refresh()
  } catch (e) {
    fail(e, 'Could not save your PIN.')
  } finally {
    busy.value = false
  }
}

async function removePin() {
  const password = window.prompt('Type your password to remove your PIN')
  if (!password) return
  busy.value = true
  try {
    await api.post('/auth/pin/remove', { password })
    msg.value = 'Your PIN was removed.'
    await refresh()
  } catch (e) {
    fail(e, 'Could not remove your PIN.')
  } finally {
    busy.value = false
  }
}

async function makeKey() {
  err.value = msg.value = ''
  busy.value = true
  try {
    await addPasskey(keyForm.value.password, keyForm.value.name.trim())
    keyForm.value = { open: false, password: '', name: '' }
    msg.value = 'Quick sign-in is set up on this device. Next time, choose “Sign in with fingerprint, Face ID or device PIN”.'
    await refresh()
  } catch (e) {
    fail(e, 'The passkey was not added.')
  } finally {
    busy.value = false
  }
}

async function renameKey(k: Passkey) {
  const name = window.prompt('Name this quick sign-in, e.g. "My phone"', k.name)?.trim()
  if (!name || name === k.name) return
  busy.value = true
  try {
    await api.post(`/auth/passkeys/${k.id}/rename`, { name })
    await refresh()
  } catch (e) {
    fail(e, 'Could not rename it.')
  } finally {
    busy.value = false
  }
}

async function removeKey(k: Passkey) {
  if (!window.confirm(`Remove quick sign-in “${k.name}”? You can still sign in with your password.`)) return
  busy.value = true
  try {
    await api.post(`/auth/passkeys/${k.id}/remove`, {})
    msg.value = 'Quick sign-in removed from that device.'
    await refresh()
  } catch (e) {
    fail(e, 'Could not remove the passkey.')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="user && (user.pin_allowed || user.passkey_allowed)" class="card">
    <div class="card-head"><h3>Quick sign-in</h3></div>
    <p v-if="msg" class="ok">{{ msg }}</p>
    <p v-if="err" class="alert error" role="alert">{{ err }}</p>

    <template v-if="user.pin_allowed">
      <h4>Staff PIN <span class="pill" :class="user.pin_set ? '' : 'neutral'">{{ user.pin_set ? 'Set' : 'Not set' }}</span></h4>
      <p class="muted small">Six digits for signing in on the restaurant’s approved tills. It never works anywhere
        else. Keep it to yourself: everything done with it is recorded under your name.</p>
      <div v-if="!pinForm.open" class="row wrap">
        <button class="btn btn-outline btn-sm" :disabled="busy" @click="pinForm.open = true">{{ user.pin_set ? 'Change PIN' : 'Set up a PIN' }}</button>
        <button v-if="user.pin_set" class="btn btn-ghost btn-sm" :disabled="busy" @click="removePin">Remove PIN</button>
      </div>
      <form v-else class="stack-form" @submit.prevent="savePin">
        <label class="field">Your password <input v-model="pinForm.password" class="input" type="password" autocomplete="current-password" required /></label>
        <label class="field">New PIN <input v-model="pinForm.pin" class="input" type="password" inputmode="numeric" maxlength="6" autocomplete="off" required /></label>
        <label class="field">New PIN again <input v-model="pinForm.again" class="input" type="password" inputmode="numeric" maxlength="6" autocomplete="off" required /></label>
        <p class="muted small">Not 123456, 000000, the same digit six times, or digits in a row.</p>
        <div class="row"><button class="btn btn-primary btn-sm" :disabled="busy">Save PIN</button>
          <button type="button" class="btn btn-ghost btn-sm" @click="pinForm.open = false">Cancel</button></div>
      </form>
    </template>

    <template v-if="user.passkey_allowed">
      <h4>Fingerprint, Face ID or device PIN <span class="pill neutral">{{ keys.length }}</span></h4>
      <p class="muted small">Sign in with this phone’s or computer’s own lock: fingerprint, face or its PIN (the device
        decides which). The restaurant never receives your fingerprint, face or device PIN.
        <b>Only set one up on a device that only you use</b>: anyone who can unlock the device could use it.</p>
      <ul v-if="keys.length" class="keys">
        <li v-for="k in keys" :key="k.id"><span><b>{{ k.name }}</b> · added {{ new Date(k.created_at).toLocaleDateString() }}
          <span v-if="k.last_used_at" class="muted"> · last used {{ new Date(k.last_used_at).toLocaleString() }}</span></span>
          <span class="row"><button class="btn btn-ghost btn-sm" :disabled="busy" @click="renameKey(k)">Rename</button>
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="removeKey(k)">Remove</button></span></li>
      </ul>
      <p class="muted small"><RouterLink to="/help/sign-in">How quick sign-in works, with steps for your device</RouterLink></p>
      <p v-if="!canMake" class="muted small">This device cannot set up quick sign-in (no fingerprint, face or screen lock set
        up, or the browser does not support it). Use your password, or set one up on your own phone.</p>
      <template v-else>
        <button v-if="!keyForm.open" class="btn btn-outline btn-sm" :disabled="busy" @click="keyForm.open = true">Set up quick sign-in</button>
        <form v-else class="stack-form" @submit.prevent="makeKey">
          <label class="field">Your password <input v-model="keyForm.password" class="input" type="password" autocomplete="current-password" required /></label>
          <label class="field">Name for this device <span class="muted">(optional)</span>
            <input v-model="keyForm.name" class="input" maxlength="60" placeholder="My phone" /></label>
          <div class="row"><button class="btn btn-primary btn-sm" :disabled="busy || !keyForm.password">Continue</button>
            <button type="button" class="btn btn-ghost btn-sm" @click="keyForm.open = false">Cancel</button></div>
        </form>
      </template>
    </template>
  </div>
</template>

<style scoped>
h4 { margin: 0.8rem 0 0.2rem; display: flex; align-items: center; gap: 0.5rem; }
.stack-form { display: grid; gap: 0.5rem; max-width: 360px; }
.keys { list-style: none; margin: 0.3rem 0; padding: 0; display: grid; gap: 0.35rem; }
.keys li { display: flex; justify-content: space-between; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
</style>
