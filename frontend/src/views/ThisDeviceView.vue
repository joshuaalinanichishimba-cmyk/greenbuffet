<!--
  This device: what it needs to keep selling when the internet is down, and
  how it is doing.

  1. Register the device (once). An owner approves it; an owner registering
     it approves it at once.
  2. Prepare offline access for yourself: choose a PIN. The server signs a
     pass for you on this device for a limited time. Do it at the start of
     each shift; it renews the pass.
  3. Connection and sending: whether the server answers, what is waiting
     to be sent, and a button to send now.
  4. Diagnostics for IT: versions, the service worker, storage, the local
     database. Nothing secret is shown or copied: no passwords, PINs, tokens
     or keys.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import { ApiError, APP_VERSION, api, lastAnswerAt } from '../services/api'
import { updateReady, workerState, workerVersion, applyUpdate, busy as tillBusy } from '../services/appUpdate'
import { install } from '../services/install'
import { kwacha } from '../services/money'
import {
  DB_VERSION, keepMenu, lastReached, lastSyncError, lastSynced, problemCount, reachable, syncNow, syncing, waitingCount, waitingNgwee,
} from '../services/offline'
import {
  addBiometric, askToKeepStorage, biometricAvailable, device, removeBiometric, forgetPass, loadDevice, myPass, persisted, pinProblem, prepareOffline, recentEvents,
  registerDevice, reportIn, storageFigures, storageNote, supported, unsentEvents, type PassSummary,
} from '../services/offlineDevice'
import { session } from '../stores/session'
import { connectThermal, forgetThermal, printDirect, thermalReady, thermalSupported } from '../services/thermal'

const name = ref('')
const pin = ref('')
const pin2 = ref('')
const note = ref('')
const error = ref('')
const busy = ref(false)
const mine = ref<PassSummary | null>(null)
const storage = ref<{ usage: number; quota: number } | null>(null)
const swVersion = ref('')
const events = ref<Awaited<ReturnType<typeof recentEvents>>>([])
const unsent = ref(0)
const checking = ref(false)
const canBiometric = ref(false)

const me = computed(() => session.user.value)
const mayUse = computed(() => session.can('offline.use'))
const when = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'never'
const mb = (n: number) => `${(n / 1024 / 1024).toFixed(n > 100 * 1024 * 1024 ? 0 : 1)} MB`

const answeredAt = ref('')
async function refresh() {
  answeredAt.value = lastAnswerAt
  await loadDevice()
  if (me.value) mine.value = await myPass(me.value.id)
  storage.value = await storageFigures()
  swVersion.value = await workerVersion()
  events.value = await recentEvents(25)
  unsent.value = await unsentEvents()
  await askToKeepStorage()
}

onMounted(async () => {
  canBiometric.value = await biometricAvailable()
  await refresh()
  if (!session.offline.value && reachable.value && me.value && device.value) {
    await reportIn(me.value.id).catch(() => undefined)
    await refresh()
  }
})

function fail(e: unknown) {
  error.value = e instanceof ApiError ? e.message : e instanceof Error ? e.message : 'That did not work.'
}

async function register() {
  if (name.value.trim().length < 2) {
    error.value = 'Give the device a name people will recognise, such as "Counter till".'
    return
  }
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    const d = await registerDevice(name.value.trim())
    note.value = d.status === 'approved'
      ? 'Registered and approved. Each cashier can now prepare offline access here.'
      : 'Registered. An owner has been asked to approve it under Offline devices.'
    await refresh()
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}

async function prepare() {
  error.value = ''
  note.value = ''
  const problem = pinProblem(pin.value)
  if (problem) return (error.value = problem)
  if (pin.value !== pin2.value) return (error.value = 'The two PINs are not the same.')
  busy.value = true
  try {
    mine.value = await prepareOffline(me.value!.id, pin.value)
    note.value = `Ready. If the internet drops, unlock the till with this PIN until ${when(mine.value.expires_at)}.`
    pin.value = ''
    pin2.value = ''
    await refresh()
  } catch (e) {
    fail(e)
  } finally {
    busy.value = false
  }
}

async function biometricOn() {
  error.value = ''
  note.value = ''
  try {
    await addBiometric(me.value!.id, me.value!.name)
    note.value = 'Fingerprint or face unlock is set up. Offline, you can use it instead of the PIN; the PIN still works.'
    await refresh()
  } catch (e) {
    fail(e instanceof DOMException ? new Error('Fingerprint or face was not set up (cancelled or not available).') : e)
  }
}

async function biometricOff() {
  await removeBiometric(me.value!.id)
  note.value = 'Fingerprint or face unlock removed from this device.'
  await refresh()
}

async function remove() {
  if (!me.value) return
  await forgetPass(me.value.id, 'removed by its holder')
  await refresh()
}

const baud = ref(19200)
const columns = ref<32 | 42>(42)
async function connectPrinter() {
  error.value = ''
  note.value = ''
  try {
    await connectThermal(baud.value, columns.value)
    note.value = 'Receipt printer connected. Press Test print to check it.'
  } catch (e) {
    fail(e instanceof DOMException ? new Error('No printer was chosen.') : e)
  }
}
async function testPrint() {
  const lines = ['The Green Buffet', 'Test print', new Date().toLocaleString('en-GB'), '', '', '']
  const bytes = new Uint8Array([0x1b, 0x40, ...new TextEncoder().encode(lines.join('\n')), 0x1d, 0x56, 0x42, 0x03])
  note.value = (await printDirect(bytes)) ? 'Test sent to the printer.' : ''
}

async function refreshMenu() {
  error.value = ''
  note.value = ''
  try {
    const [c, p] = await Promise.all([api.menuCategories(), api.menuProducts()])
    await keepMenu(c, p)
    note.value = 'The menu and prices kept on this device are now up to date.'
  } catch {
    error.value = 'The menu could not be loaded from the server right now.'
  }
}

async function sendNow() {
  checking.value = true
  error.value = ''
  try {
    await api.health()
    await syncNow()
    if (me.value && !session.offline.value) await reportIn(me.value.id, true)
  } catch {
    error.value = 'The server cannot be reached right now. Sales stay here and are sent when it answers.'
  } finally {
    checking.value = false
    await refresh()
  }
}

function update() {
  if (!applyUpdate()) error.value = 'Finish the sale on the till first; the update waits until it is saved.'
}

/** Sanitised facts for IT: no names of customers, no tokens, PINs or keys. */
function diagnostics() {
  return {
    app_version: APP_VERSION, worker: workerState.value, worker_cache: swVersion.value, update_waiting: updateReady.value,
    installed: install.installed.value, secure: window.isSecureContext, local_database_version: DB_VERSION,
    storage, persisted: persisted.value, device: device.value ? { id: device.value.id, status: device.value.status,
      key_print: device.value.key_print } : null,
    server_reachable: reachable.value, last_reached: lastReached.value, last_synced: lastSynced.value,
    last_sync_error: lastSyncError.value, waiting: waitingCount.value, waiting_ngwee: waitingNgwee.value,
    problems: problemCount.value, unsent_events: unsent.value, browser: navigator.userAgent, at: new Date().toISOString(),
  }
}

function saveDiagnostics() {
  const blob = new Blob([JSON.stringify(diagnostics(), null, 2)], { type: 'application/json' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `green-buffet-device-${new Date().toISOString().slice(0, 10)}.json`
  a.click()
  URL.revokeObjectURL(a.href)
}
</script>

<template>
  <AppShell>
    <h1>This device</h1>
    <p class="muted lead">What this computer, tablet or phone needs to keep selling for cash when the internet is down.</p>
    <p v-if="note" class="ok" role="status">{{ note }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="storageNote" class="notice">{{ storageNote }}</p>

    <section class="panel">
      <h2>Register this device</h2>
      <p v-if="!supported()" class="notice">This browser cannot keep an offline sign-in: it needs a secure (https)
        address and a current browser. The system still works here online.</p>
      <template v-else-if="!device">
        <p class="muted">Done once per device. An owner approves it before anyone can work offline on it.</p>
        <div class="row">
          <input v-model="name" class="input" maxlength="60" placeholder="Name, e.g. Counter till" aria-label="Device name"
                 :disabled="session.offline.value" />
          <button class="btn btn-primary" :disabled="busy || session.offline.value || !reachable" @click="register">Register</button>
        </div>
      </template>
      <dl v-else class="facts">
        <div><dt>Name</dt><dd>{{ device.name }}</dd></div>
        <div><dt>Status</dt><dd>
          <span class="pill" :class="device.status === 'approved' ? 'ok' : 'warn'">{{
            device.status === 'approved' ? 'Approved' : device.status === 'waiting' ? 'Waiting for an owner' : 'Revoked' }}</span>
        </dd></div>
        <div v-if="device.revoke_reason"><dt>Why revoked</dt><dd>{{ device.revoke_reason }}</dd></div>
        <div><dt>Key fingerprint</dt><dd><code>{{ device.key_print }}</code></dd></div>
        <div><dt>Last checked with the server</dt><dd>{{ when(device.checked_at) }}</dd></div>
      </dl>
    </section>

    <section v-if="device && device.status !== 'revoked'" class="panel">
      <h2>Your offline access</h2>
      <p v-if="!mayUse && !session.offline.value" class="muted">Offline selling is not switched on for your account.
        An owner can allow it on Roles.</p>
      <template v-else>
        <p v-if="mine" class="facts-line">
          <span class="pill" :class="mine.state === 'ready' ? 'ok' : 'warn'">{{ mine.state === 'ready' ? 'Ready' : mine.state === 'expired' ? 'Expired' : 'Locked' }}</span>
          Until {{ when(mine.expires_at) }}
        </p>
        <p v-else class="muted">Not prepared on this device yet.</p>
        <template v-if="!session.offline.value">
          <p class="muted small">Choose a PIN of 6 to 12 digits that only you know. It stays on this device. Preparing
            again (at the start of each shift) renews your access.</p>
          <div class="row">
            <input v-model="pin" class="input" type="password" inputmode="numeric" maxlength="12" autocomplete="new-password"
                   placeholder="New PIN" aria-label="New offline PIN" />
            <input v-model="pin2" class="input" type="password" inputmode="numeric" maxlength="12" autocomplete="new-password"
                   placeholder="PIN again" aria-label="Offline PIN again" />
            <button class="btn btn-primary" :disabled="busy || device.status !== 'approved' || !reachable" @click="prepare">
              {{ mine ? 'Renew' : 'Prepare for offline' }}
            </button>
          </div>
          <p v-if="device.status !== 'approved'" class="muted small">Waiting for an owner to approve the device.</p>
          <div v-if="mine && mine.state === 'ready' && canBiometric" class="row">
            <button v-if="!mine.biometric" class="btn btn-quiet btn-small" @click="biometricOn">
              Also unlock with fingerprint or face
            </button>
            <template v-else>
              <span class="pill ok">Fingerprint or face is set up</span>
              <button class="btn btn-ghost btn-small" @click="biometricOff">Remove it</button>
            </template>
          </div>
          <button v-if="mine" class="btn btn-ghost btn-small" @click="remove">Remove my offline access from this device</button>
        </template>
      </template>
    </section>

    <section class="panel">
      <h2>Connection and sending</h2>
      <dl class="facts">
        <div><dt>Server</dt><dd>
          <span class="pill" :class="reachable ? 'ok' : 'warn'">{{ reachable ? 'Answering' : 'Not reachable' }}</span>
        </dd></div>
        <div><dt>Last answered</dt><dd>{{ when(lastReached || answeredAt) }}</dd></div>
        <div><dt>Last sales sent</dt><dd>{{ when(lastSynced) }}</dd></div>
        <div><dt>Waiting to send</dt><dd>{{ waitingCount }}<template v-if="waitingCount"> · {{ kwacha(waitingNgwee) }}</template></dd></div>
        <div><dt>Need a manager</dt><dd>{{ problemCount }}</dd></div>
        <div v-if="lastSyncError"><dt>Last problem</dt><dd>{{ lastSyncError }}</dd></div>
      </dl>
      <button class="btn btn-primary" :disabled="checking || syncing || session.offline.value" @click="sendNow">
        {{ syncing ? 'Sending...' : 'Check the connection and send now' }}
      </button>
      <button class="btn btn-ghost btn-small" :disabled="session.offline.value || !reachable" @click="refreshMenu">
        Refresh the menu kept on this device
      </button>
      <p v-if="session.offline.value" class="muted small">Signed in offline: sales are sent after an online sign-in.</p>
    </section>

    <section class="panel">
      <h2>Receipt printer</h2>
      <p v-if="!thermalSupported" class="muted">This browser prints through the print window. Printing straight to a
        receipt printer needs Chrome or Edge on a computer.</p>
      <template v-else>
        <p class="muted small">For a thermal printer plugged in by USB that shows up as a COM (serial) port. Once
          connected, receipts and kitchen tickets print straight to it and the paper is cut; if it is unplugged, the
          print window is used instead. Printers installed only with a Windows printer driver keep using the print
          window.</p>
        <p v-if="thermalReady"><span class="pill ok">Connected</span></p>
        <div class="row">
          <label>Speed <select v-model.number="baud" class="input short"><option :value="9600">9600</option>
            <option :value="19200">19200</option><option :value="38400">38400</option>
            <option :value="115200">115200</option></select></label>
          <label>Paper <select v-model.number="columns" class="input short"><option :value="42">80 mm</option>
            <option :value="32">58 mm</option></select></label>
          <button class="btn btn-primary btn-small" @click="connectPrinter">{{ thermalReady ? 'Change printer' : 'Connect a receipt printer' }}</button>
          <button v-if="thermalReady" class="btn btn-quiet btn-small" @click="testPrint">Test print</button>
          <button v-if="thermalReady" class="btn btn-ghost btn-small" @click="forgetThermal">Disconnect</button>
        </div>
      </template>
    </section>

    <section class="panel">
      <h2>Diagnostics</h2>
      <dl class="facts">
        <div><dt>App version</dt><dd>{{ APP_VERSION }}</dd></div>
        <div><dt>Service worker</dt><dd>{{ workerState }} · {{ swVersion }}</dd></div>
        <div><dt>Update</dt><dd>
          <template v-if="updateReady">Ready <button class="btn btn-small btn-primary" :disabled="tillBusy" @click="update">Update now</button></template>
          <template v-else>None waiting</template>
        </dd></div>
        <div><dt>Installed as an app</dt><dd>{{ install.installed.value ? 'Yes' : 'No' }}</dd></div>
        <div><dt>Secure address</dt><dd>{{ install.secure ? 'Yes' : 'No (offline sign-in and installing need https)' }}</dd></div>
        <div><dt>Local database</dt><dd>version {{ DB_VERSION }}</dd></div>
        <div><dt>Storage</dt><dd>{{ storage ? `${mb(storage.usage)} of ${mb(storage.quota)}` : 'Not reported' }} ·
          {{ persisted === true ? 'kept by the browser' : persisted === false ? 'may be cleared by the browser' : 'unknown' }}</dd></div>
        <div><dt>Events not yet sent</dt><dd>{{ unsent }}</dd></div>
      </dl>
      <button class="btn btn-ghost btn-small" @click="saveDiagnostics">Save diagnostics for IT</button>
      <details class="events">
        <summary>Recent events on this device</summary>
        <ul>
          <li v-for="e in events" :key="e.id"><span class="muted">{{ when(e.at) }}</span> {{ e.kind.replace('_', ' ') }}
            <template v-if="e.user_name">· {{ e.user_name }}</template><template v-if="e.detail"> · {{ e.detail }}</template>
            <span v-if="!e.sent" class="muted">(not sent yet)</span></li>
          <li v-if="!events.length" class="muted">Nothing yet.</li>
        </ul>
      </details>
    </section>
  </AppShell>
</template>

<style scoped>
.lead { margin-top: -.4rem; }
h2 { font-size: 1.05rem; margin: 0 0 .6rem; }
.row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin: .5rem 0; }
.row .input { flex: 1 1 10rem; min-width: 0; }
.facts { margin: 0 0 .8rem; display: grid; gap: .35rem; }
.facts div { display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; font-weight: 600; text-align: right; overflow-wrap: anywhere; }
.facts-line { display: flex; gap: .5rem; align-items: center; }
.ok { color: var(--green-deep); font-weight: 600; }
.error { color: var(--danger); font-weight: 600; }
.small { font-size: .84rem; }
.short { width: auto; min-width: 6rem; }
.events ul { margin: .5rem 0 0; padding-left: 1rem; display: grid; gap: .25rem; font-size: .88rem; }
.pill.ok { background: var(--ok-soft); color: var(--green-deep); }
</style>
