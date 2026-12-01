<!--
  Offline devices, for the owners (IT can look but not change anything).

  - How long an offline pass lasts.
  - Every registered device: approve, revoke, who holds a pass on it, and
    what it last reported (sales waiting and their value), with the time of
    that report. A device that is offline cannot report: sales on it now are
    not in these figures, and the page says so.
  - Offline sales from the last 30 days the server has, how long they took
    to arrive, and the ones marked for a look.
  - The devices' own record of events (unlocks, wrong PINs, revocations).
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import { ApiError, api } from '../services/api'
import { kwacha } from '../services/money'

interface Person { user_id: string; name: string; issued_at: string; expires_at: string; state: string }
interface Device {
  id: string; name: string; status: string; key_print: string; registered_by: string; registered_at: string
  decided_by: string; decided_at: string | null; revoke_reason: string; last_seen_at: string | null
  last_sync_at: string | null; reported_at: string | null; reported_waiting: number; reported_waiting_ngwee: number
  reported_problems: number; app_version: string; people: Person[]
}
interface Data {
  devices: Device[]; hours: number; can_manage: boolean
  last_30_days: { sales: number; value_ngwee: number; average_delay_minutes: number | null; longest_delay_minutes: number | null }
  to_review: { number: string; total_ngwee: number; taken_at: string | null; why: string; by: string }[]
  events: { at: string; received_at: string; kind: string; detail: string; user: string; device_id: string }[]
}

const data = ref<Data | null>(null)
const error = ref('')
const note = ref('')
const hours = ref(12)
const revoking = ref<{ id: string; reason: string } | null>(null)

const when = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'never'
const ago = (iso?: string | null) => {
  if (!iso) return ''
  const m = Math.round((Date.now() - Date.parse(iso)) / 60000)
  return m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`
}
const deviceName = (id: string) => data.value?.devices.find((d) => d.id === id)?.name ?? 'Unknown device'
const waitingTotal = computed(() => (data.value?.devices ?? []).filter((d) => d.status !== 'revoked')
  .reduce((t, d) => t + d.reported_waiting_ngwee, 0))

async function load() {
  try {
    data.value = await api.get<Data>('/offline/devices')
    hours.value = data.value.hours
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the devices.'
  }
}
onMounted(load)

async function act(fn: () => Promise<unknown>, done: string) {
  error.value = ''
  note.value = ''
  try {
    await fn()
    note.value = done
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'That did not work.'
  }
}

const approve = (d: Device) => act(() => api.post(`/offline/devices/${d.id}/approve`, {}), `${d.name} approved.`)
const saveHours = () => act(() => api.put('/offline/policy', { hours: hours.value }),
  `Offline passes now last ${hours.value} hours. Passes already issued keep their own end time.`)
async function revoke() {
  if (!revoking.value) return
  const r = revoking.value
  await act(() => api.post(`/offline/devices/${r.id}/revoke`, { reason: r.reason }),
    'Revoked. It cannot get new passes, and learns of it the moment it reconnects.')
  revoking.value = null
}
</script>

<template>
  <AppShell>
    <h1>Offline devices</h1>
    <p class="muted lead">Tills that may keep selling for cash when the internet is down, and what they last reported.</p>
    <p v-if="note" class="ok" role="status">{{ note }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>

    <template v-if="data">
      <section class="panel">
        <h2>The rule</h2>
        <p class="muted">An offline pass lets one person sell for cash on one device. Nothing else works offline:
          refunds, discounts, prices, accounts, payroll and settings all need the server.</p>
        <div class="row">
          <label for="hours">A pass lasts</label>
          <input id="hours" v-model.number="hours" class="input short" type="number" min="1" max="72" :disabled="!data.can_manage" />
          <span>hours</span>
          <button v-if="data.can_manage" class="btn btn-primary btn-small" @click="saveHours">Save</button>
        </div>
      </section>

      <section class="panel">
        <h2>Devices</h2>
        <p class="notice">What a device reports is only as fresh as its last contact. Sales taken on a device
          that is offline right now are not counted until it reconnects.
          Last reported, all devices: {{ kwacha(waitingTotal) }} waiting to send.</p>
        <p v-if="!data.devices.length" class="muted">No device is registered yet. Registering is done on the device
          itself, under This device.</p>
        <article v-for="d in data.devices" :key="d.id" class="device" :class="d.status">
          <header>
            <div>
              <b>{{ d.name }}</b>
              <span class="pill" :class="d.status === 'approved' ? 'ok' : 'warn'">{{ d.status }}</span>
            </div>
            <div v-if="data.can_manage" class="actions">
              <button v-if="d.status === 'waiting'" class="btn btn-primary btn-small" @click="approve(d)">Approve</button>
              <button v-if="d.status !== 'revoked'" class="btn btn-ghost btn-small" @click="revoking = { id: d.id, reason: '' }">Revoke</button>
            </div>
          </header>
          <div v-if="revoking?.id === d.id" class="row">
            <input v-model="revoking.reason" class="input" placeholder="Why, e.g. stolen, replaced" aria-label="Reason" />
            <button class="btn btn-danger btn-small" :disabled="!revoking.reason.trim()" @click="revoke">Revoke it</button>
            <button class="btn btn-ghost btn-small" @click="revoking = null">Cancel</button>
          </div>
          <dl class="facts">
            <div><dt>Registered</dt><dd>{{ when(d.registered_at) }} by {{ d.registered_by }}</dd></div>
            <div v-if="d.decided_by"><dt>{{ d.status === 'revoked' ? 'Revoked' : 'Approved' }}</dt><dd>{{ when(d.decided_at) }} by {{ d.decided_by }}</dd></div>
            <div v-if="d.revoke_reason"><dt>Why</dt><dd>{{ d.revoke_reason }}</dd></div>
            <div><dt>Last in touch</dt><dd>{{ when(d.last_seen_at) }} <span class="muted">{{ ago(d.last_seen_at) }}</span></dd></div>
            <div><dt>Last sales sent</dt><dd>{{ when(d.last_sync_at) }}</dd></div>
            <div><dt>Reported waiting</dt><dd>{{ d.reported_waiting }} · {{ kwacha(d.reported_waiting_ngwee) }}
              <span class="muted">as of {{ when(d.reported_at) }}</span></dd></div>
            <div><dt>Reported problems</dt><dd>{{ d.reported_problems }}</dd></div>
            <div><dt>App version</dt><dd>{{ d.app_version || 'not reported' }}</dd></div>
            <div><dt>Key</dt><dd><code>{{ d.key_print }}</code></dd></div>
          </dl>
          <ul v-if="d.people.length" class="people">
            <li v-for="p in d.people" :key="p.user_id">{{ p.name }} · pass {{ p.state }}, until {{ when(p.expires_at) }}</li>
          </ul>
        </article>
      </section>

      <section class="panel">
        <h2>Offline sales, last 30 days</h2>
        <p class="muted small">From the sales the server has received. Not counted twice: each offline sale becomes one order.</p>
        <dl class="facts">
          <div><dt>Sales received</dt><dd>{{ data.last_30_days.sales }} · {{ kwacha(data.last_30_days.value_ngwee) }}</dd></div>
          <div><dt>Average time to arrive</dt><dd>{{ data.last_30_days.average_delay_minutes ?? '-' }} min</dd></div>
          <div><dt>Longest</dt><dd>{{ data.last_30_days.longest_delay_minutes ?? '-' }} min</dd></div>
        </dl>
        <h3>Marked for a look</h3>
        <p v-if="!data.to_review.length" class="muted">Nothing marked.</p>
        <ul class="review">
          <li v-for="r in data.to_review" :key="r.number"><b>{{ r.number }}</b> · {{ kwacha(r.total_ngwee) }} · {{ r.by }} ·
            {{ when(r.taken_at) }}<br /><span class="muted">{{ r.why }}</span></li>
        </ul>
      </section>

      <section class="panel">
        <h2>What happened on the devices</h2>
        <p class="muted small">Sent by each device when it reconnects. The device's clock time is shown, with the
          server's time of arrival beside it, because a device's clock can be wrong.</p>
        <ul class="review">
          <li v-for="(e, i) in data.events" :key="i">
            {{ when(e.at) }} · {{ deviceName(e.device_id) }} · {{ e.kind.replace('_', ' ') }}<template v-if="e.user"> · {{ e.user }}</template>
            <template v-if="e.detail"> · {{ e.detail }}</template> <span class="muted">(arrived {{ when(e.received_at) }})</span>
          </li>
          <li v-if="!data.events.length" class="muted">Nothing yet.</li>
        </ul>
      </section>
    </template>
  </AppShell>
</template>

<style scoped>
.lead { margin-top: -.4rem; }
h2 { font-size: 1.05rem; margin: 0 0 .6rem; }
h3 { font-size: .95rem; margin: 1rem 0 .4rem; }
.row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin: .5rem 0; }
.row .input { flex: 1 1 10rem; min-width: 0; }
.short { flex: 0 0 5.5rem !important; }
.device { border: 1px solid var(--line); border-radius: 12px; padding: .9rem 1rem; margin-top: .8rem; }
.device.revoked { opacity: .75; }
.device header { display: flex; justify-content: space-between; align-items: center; gap: .6rem; flex-wrap: wrap; }
.device header > div { display: flex; gap: .5rem; align-items: center; }
.facts { margin: .6rem 0 0; display: grid; gap: .3rem; font-size: .9rem; }
.facts div { display: flex; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; font-weight: 600; text-align: right; }
.people, .review { margin: .6rem 0 0; padding-left: 1.1rem; display: grid; gap: .35rem; font-size: .9rem; }
.ok { color: var(--green-deep); font-weight: 600; }
.error { color: var(--danger); font-weight: 600; }
.small { font-size: .84rem; }
.pill.ok { background: var(--ok-soft); color: var(--green-deep); }
</style>
