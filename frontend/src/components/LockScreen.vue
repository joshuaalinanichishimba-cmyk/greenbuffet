<!--
  The lock screen for shared counter computers.

  It covers whatever was on screen without closing it, so an order half-way
  through on the till is still there after unlocking. The server refuses the
  locked session's requests too, so the cover cannot be got round by poking
  at the page.

  Only the person who locked it can unlock it, with their own password.
  When the server cannot be reached, a cashier whose offline access is
  prepared on this device unlocks with their offline PIN instead, checked on
  the device with the same attempt limits as Offline Mode, so a dropped
  connection never leaves the till covered. Back online, the server asks for
  the password again if it still has the session locked.
  Anyone else taps "Switch employee": this session is signed out (its till
  basket is kept for its owner), and they sign in as themselves, so every
  sale is in the name of whoever made it.
  On a till approved for Quick Staff Login (1.40.0) the person can unlock
  with their own staff PIN instead, checked by the server with the till's
  proof, the same limits as PIN sign-in, and only for their own session.
-->
<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import Avatar from './Avatar.vue'
import { ApiError, api } from '../services/api'
import { myPass, unlockOffline } from '../services/offlineDevice'
import { session } from '../stores/session'
import PinPad from './auth/PinPad.vue'
import { checkTill, isManagement, passkeysPossible, pinUnlock, till, useOwnPasskey } from '../services/staffAuth'
import { announce } from '../services/presence'

// 1.49.0: management accounts with quick sign-in unlock with it.
const quick = ref(false)
async function unlockWithPasskey() {
  busy.value = true
  error.value = ''
  try {
    if (await useOwnPasskey('unlock')) {
      session.locked.value = false
      announce('unlock')
    } else {
      quick.value = false
      error.value = 'Quick sign-in is not set up for your account. Use your password.'
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Quick sign-in did not work. Use your password.'
  } finally {
    busy.value = false
  }
}

const router = useRouter()
const password = ref('')
const error = ref('')
const busy = ref(false)
const box = ref<HTMLInputElement | null>(null)
const pinMode = ref(false)
const pin = ref('')

// Staff PIN unlock on an approved till (server-checked).
const staffPin = ref(false)
const pad = ref<InstanceType<typeof PinPad> | null>(null)
watch(() => session.locked.value, async (on) => {
  if (on) {
    password.value = ''
    error.value = ''
    staffPin.value = false
    const t = await checkTill()
    staffPin.value = !!(t?.quick_login && session.user.value?.pin_set && session.user.value?.pin_allowed)
    quick.value = passkeysPossible() && isManagement(session.user.value?.role_id) && !!session.user.value?.passkeys
    await nextTick()
    box.value?.focus()
  }
}, { immediate: true })

async function unlockWithStaffPin(value: string) {
  busy.value = true
  error.value = ''
  try {
    await pinUnlock(value)
    session.locked.value = false
    announce('unlock')
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : (e as Error).message
    pad.value?.clear()
    if (e instanceof ApiError && (e.status === 403 || e.status === 0)) staffPin.value = false
  } finally {
    busy.value = false
  }
}

async function unlock() {
  if (!password.value) return
  busy.value = true
  error.value = ''
  try {
    await api.post('/auth/unlock', { password: password.value })
    session.locked.value = false
    announce('unlock')
    password.value = ''
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not unlock.'
    password.value = ''
    if (e instanceof ApiError && e.status === 409) await switchPerson()
    if (e instanceof ApiError && e.status === 0 && session.user.value) {
      const pass = await myPass(session.user.value.id).catch(() => null)
      if (pass?.state === 'ready') {
        pinMode.value = true
        error.value = 'The server cannot be reached. Unlock with your offline PIN.'
      } else {
        error.value = 'The server cannot be reached, and offline access is not prepared for you on this device. '
          + 'Wait for the connection, or ask a manager.'
      }
    }
  } finally {
    busy.value = false
  }
}

async function unlockWithPin() {
  if (!pin.value || !session.user.value) return
  busy.value = true
  try {
    const r = await unlockOffline(session.user.value.id, pin.value)
    pin.value = ''
    if (r.ok) {
      session.locked.value = false
      pinMode.value = false
      error.value = ''
    } else error.value = r.reason
  } finally {
    busy.value = false
  }
}

async function switchPerson() {
  await session.signOutEverywhere(true)
  router.replace('/login')
}
</script>

<template>
  <div v-if="session.locked.value && session.user.value" class="lock" role="dialog" aria-modal="true" aria-label="Screen locked">
    <form class="card" @submit.prevent="pinMode ? unlockWithPin() : unlock()">
      <Avatar :user-id="session.user.value.id" :name="session.user.value.name" :photo-id="session.user.value.photo_id" :size="76" status="away" />
      <h2>{{ isManagement(session.user.value.role_id) ? `Welcome back, ${session.user.value.name.split(' ')[0]}` : session.user.value.name }}</h2>
      <p class="muted">{{ session.user.value.role_label }} · screen locked</p>
      <p v-if="isManagement(session.user.value.role_id)" class="muted small">Your workspace was locked to keep it secure. Your work is still open.</p>
      <button v-if="quick && !pinMode" type="button" class="btn btn-primary btn-block" :disabled="busy" @click="unlockWithPasskey">
        Unlock with fingerprint, Face ID or device PIN
      </button>
      <template v-if="staffPin && !pinMode">
        <PinPad ref="pad" :busy="busy" label="Enter your staff PIN" @done="unlockWithStaffPin" />
        <p v-if="error" class="error">{{ error }}</p>
        <button type="button" class="btn btn-ghost btn-block" @click="staffPin = false; error = ''">Use my password</button>
      </template>
      <template v-else-if="!pinMode">
        <label class="sr" for="lock-pw">Password</label>
        <input id="lock-pw" ref="box" v-model="password" class="input" type="password" autocomplete="current-password"
               placeholder="Your password" :disabled="busy" />
      </template>
      <template v-else>
        <label class="sr" for="lock-pin">Offline PIN</label>
        <input id="lock-pin" v-model="pin" class="input" type="password" inputmode="numeric" autocomplete="off"
               maxlength="12" placeholder="Your offline PIN" :disabled="busy" />
      </template>
      <template v-if="!staffPin || pinMode">
        <p v-if="error" class="error">{{ error }}</p>
        <button :class="['btn', 'btn-block', quick && !pinMode ? 'btn-ghost' : 'btn-primary']" :disabled="busy || (pinMode ? !pin : !password)">{{ busy ? 'Checking…' : (quick && !pinMode ? 'Unlock with password' : 'Unlock') }}</button>
      </template>
      <button v-if="!staffPin && !pinMode && till?.quick_login && session.user.value.pin_set" type="button"
              class="btn btn-ghost btn-block" @click="staffPin = true; error = ''">Use my staff PIN</button>
      <button v-if="pinMode" type="button" class="btn btn-ghost btn-block" @click="pinMode = false; error = ''">Use my password</button>
      <button type="button" class="btn btn-ghost btn-block" :disabled="busy" @click="switchPerson">
        Not {{ session.user.value.name.split(' ')[0] }}? Switch employee
      </button>
      <RouterLink v-if="isManagement(session.user.value.role_id)" to="/help/sign-in" class="small" target="_blank">Need help?</RouterLink>
      <p class="hint muted small">What was on screen is kept. Switching employee signs this account out here;
        anything left in the till basket waits for {{ session.user.value.name.split(' ')[0] }}.</p>
    </form>
  </div>
</template>

<style scoped>
.lock {
  position: fixed; inset: 0; z-index: 200; display: grid; place-items: center; padding: 16px;
  background: color-mix(in srgb, var(--forest) 88%, transparent); backdrop-filter: blur(6px);
}
.card {
  width: min(380px, 100%); background: var(--paper); border-radius: 20px; padding: 2rem 1.5rem 1.5rem;
  display: grid; justify-items: center; gap: .75rem; text-align: center; box-shadow: var(--shadow);
}
h2 { font-size: 1.35rem; margin-top: .25rem; }
.card .input, .card .btn { width: 100%; }
.error { color: var(--danger); font-weight: 600; }
.hint { line-height: 1.4; }
</style>
