<!--
  Offline readiness on the till (1.42.0).

  When the till opens (and whenever the page loads with a shift open), this
  gets the cashier ready to keep selling for cash if the internet drops,
  without them having to remember "Prepare for offline":
  - the first time on this till, it asks them once to choose an offline PIN;
  - after that, it renews their offline pass on its own (no PIN needed), so
    every shift starts ready;
  - if the till is not set up yet, or waits for an owner's approval, or the
    server refuses, it says so in plain words and offers the next step.
  It never shows "ready" unless a pass signed by the server is stored here.
-->
<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { ApiError } from '../services/api'
import {
  device, hasOfflinePin, loadDevice, myPass, pinProblem, prepareOffline, registerDevice, renewOffline, supported,
} from '../services/offlineDevice'
import { waitingCount, waitingNgwee } from '../services/offline'
import { session } from '../stores/session'

const props = defineProps<{ shiftOpen: boolean }>()

type State = 'checking' | 'unsupported' | 'no_device' | 'waiting' | 'revoked' | 'needs_pin' | 'preparing'
  | 'ready' | 'error'
const state = ref<State>('checking')
const reason = ref('')
const until = ref('')
const pin = ref('')
const pin2 = ref('')
const pinError = ref('')
const busy = ref(false)

const allowed = computed(() => session.can('offline.use') || session.can('offline.manage'))
const me = computed(() => session.user.value)
// Renew when the pass has less than this left (passes last up to 12 hours).
const RENEW_BELOW_MS = 8 * 3600_000

function k(n: number) {
  return `K${(n / 100).toLocaleString('en-ZM', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
function clock(iso: string) {
  return new Date(iso).toLocaleTimeString('en-ZM', { hour: '2-digit', minute: '2-digit' })
}

function explain(e: unknown) {
  if (e instanceof ApiError) {
    if (e.status === 404) { state.value = 'no_device'; return }
    if (e.status === 409) { state.value = 'waiting'; return }
    if (e.status === 0) { reason.value = 'The server could not be reached, so offline sign-in could not be prepared.' }
    else reason.value = e.message
  } else {
    reason.value = e instanceof Error ? e.message : 'Offline sign-in could not be prepared.'
  }
  state.value = 'error'
}

async function check(force = false) {
  if (!allowed.value || !me.value) return
  if (!supported()) { state.value = 'unsupported'; return }
  let info = device.value ?? (await loadDevice())
  if (!info) { state.value = 'no_device'; return }
  if (info.status === 'revoked') { state.value = 'revoked'; return }
  if (info.status !== 'approved') {
    // Registering again with the same key is harmless: the server answers
    // with this till's current status (and re-creates it if it was removed).
    try { info = await registerDevice(info.name) } catch (e) { explain(e); return }
    if (info.status === 'revoked') { state.value = 'revoked'; return }
    if (info.status !== 'approved') { state.value = 'waiting'; return }
  }
  const pass = await myPass(me.value.id)
  const fresh = pass && pass.state === 'ready' && Date.parse(pass.expires_at) - Date.now() > RENEW_BELOW_MS
  if (fresh && !force) { until.value = pass!.expires_at; state.value = 'ready'; return }
  if (!(await hasOfflinePin(me.value.id))) { state.value = 'needs_pin'; return }
  state.value = 'preparing'
  try {
    const p = await renewOffline(me.value.id)
    until.value = p.expires_at
    state.value = 'ready'
  } catch (e) { explain(e) }
}

async function setUpTill() {
  busy.value = true
  reason.value = ''
  try {
    const ua = navigator.userAgent
    const kind = /iPhone|iPad/.test(ua) ? 'iPad or iPhone' : /Android/.test(ua) ? 'Android' : /Windows/.test(ua) ? 'Windows' : 'Till'
    await registerDevice(`Counter till (${kind})`)
    await check(true)
  } catch (e) { explain(e) } finally { busy.value = false }
}

async function choosePin() {
  pinError.value = pinProblem(pin.value)
  if (!pinError.value && pin.value !== pin2.value) pinError.value = 'The two PINs are not the same.'
  if (pinError.value || !me.value) return
  busy.value = true
  state.value = 'preparing'
  try {
    const p = await prepareOffline(me.value.id, pin.value)
    pin.value = pin2.value = ''
    until.value = p.expires_at
    state.value = 'ready'
  } catch (e) { explain(e) } finally { busy.value = false }
}

onMounted(() => { if (props.shiftOpen) void check() })
watch(() => props.shiftOpen, (open, was) => { if (open && !was) void check(true) })
</script>

<template>
  <section v-if="allowed && props.shiftOpen && state !== 'checking'" class="ready-card" :data-state="state"
           aria-live="polite">
    <template v-if="state === 'ready'">
      <Icon name="check" :size="18" />
      <p><b>Ready for offline cash sales</b> until {{ clock(until) }}.
        If the internet drops, sign in with your offline PIN.
        <template v-if="waitingCount"> {{ waitingCount }} sale(s), {{ k(waitingNgwee) }}, waiting to be sent.</template>
      </p>
    </template>

    <template v-else-if="state === 'preparing'">
      <span class="spinner" aria-hidden="true" /><p>Getting this till ready for offline sales…</p>
    </template>

    <template v-else-if="state === 'needs_pin'">
      <Icon name="lock" :size="18" />
      <form class="pin-form" novalidate @submit.prevent="choosePin">
        <p><b>Choose your offline PIN (once).</b> If the internet drops, you sign in with it to keep taking cash.
          6 to 12 digits; not your phone number or birthday.</p>
        <div class="row">
          <input v-model="pin" type="password" inputmode="numeric" autocomplete="new-password" maxlength="12"
                 aria-label="Offline PIN" placeholder="Offline PIN" />
          <input v-model="pin2" type="password" inputmode="numeric" autocomplete="new-password" maxlength="12"
                 aria-label="Type it again" placeholder="Type it again" />
          <button class="btn btn-primary btn-sm" :disabled="busy || !pin || !pin2">Save PIN</button>
        </div>
        <p v-if="pinError" class="err" role="alert">{{ pinError }}</p>
      </form>
    </template>

    <template v-else-if="state === 'no_device'">
      <Icon name="alert" :size="18" />
      <p><b>This till is not set up for offline sales.</b> Set it up once; an owner then approves it.</p>
      <button class="btn btn-primary btn-sm" :disabled="busy" @click="setUpTill">Set up this till</button>
    </template>

    <template v-else-if="state === 'waiting'">
      <Icon name="clock" :size="18" />
      <p><b>Waiting for an owner to approve this till</b> (Offline devices). Online sales work as normal.</p>
      <button class="btn btn-quiet btn-sm" @click="check(true)">Check again</button>
    </template>

    <template v-else-if="state === 'revoked'">
      <Icon name="alert" :size="18" />
      <p><b>An owner switched off offline sales on this till.</b> Online sales work as normal.</p>
    </template>

    <template v-else-if="state === 'unsupported'">
      <Icon name="alert" :size="18" />
      <p><b>This browser cannot take offline sales.</b> Use Chrome or Edge, opened from the installed app.</p>
    </template>

    <template v-else-if="state === 'error'">
      <Icon name="alert" :size="18" />
      <p><b>Not ready for offline sales.</b> {{ reason }} Online sales work as normal.</p>
      <button class="btn btn-quiet btn-sm" @click="check(true)">Try again</button>
    </template>
  </section>
</template>

<style scoped>
.ready-card { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem .8rem; padding: .7rem .9rem; border-radius: 12px;
  border: 1px solid var(--line); background: var(--cream); font-size: .9rem; }
.ready-card p { margin: 0; flex: 1 1 260px; line-height: 1.4; }
.ready-card[data-state='ready'] { background: var(--leaf-soft); border-color: color-mix(in srgb, var(--green) 35%, var(--line)); }
.ready-card[data-state='ready'] :deep(svg) { color: var(--green-deep); }
.ready-card[data-state='error'], .ready-card[data-state='revoked'], .ready-card[data-state='no_device'] {
  border-color: color-mix(in srgb, var(--warn, #b7791f) 45%, var(--line)); }
.pin-form { flex: 1 1 100%; display: grid; gap: .5rem; }
.pin-form .row { display: flex; flex-wrap: wrap; gap: .5rem; }
.pin-form input { flex: 1 1 140px; min-height: 44px; padding: 0 .75rem; border: 1px solid var(--line); border-radius: 10px;
  font: inherit; letter-spacing: .2em; background: var(--paper); }
.err { color: var(--danger); font-size: .85rem; }
.spinner { width: 16px; height: 16px; border-radius: 50%; border: 2px solid currentColor; border-right-color: transparent;
  animation: or-spin .8s linear infinite; }
@keyframes or-spin { to { transform: rotate(360deg); } }
</style>
