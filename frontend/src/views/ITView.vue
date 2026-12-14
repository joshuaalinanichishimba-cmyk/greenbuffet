<!--
  The IT workspace. One page with sections, not a dozen dashboards:

    Health      what is working, measured just now, and the full diagnostics
    Repairs     integrity checks and the fixed list of repairs, with history
    Controls    emergency switches: cash only, stop orders, read-only
    Incidents   faults being worked on, from first report to root cause
    Tickets     problems reported by the staff
    Errors      what the server could not handle, grouped
    Security    sign-in failures, refusals, lockouts, rate limits
    Audit       technical and security actions, unchangeable
    Resources   database size, memory, files

  Every status shown comes from a check the server ran. What cannot be
  checked from here says so.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import Icon from '../components/Icon.vue'
import BackupsPanel from '../components/BackupsPanel.vue'
import { ApiError, api } from '../services/api'
import { ago, clock } from '../services/presence'
import { session } from '../stores/session'

type Status = 'operational' | 'degraded' | 'critical' | 'offline' | 'unknown' | 'not_configured'
interface Check { key: string; label: string; status: Status; detail: string; measured_at: string; repair?: string | null }
interface Control { key: string; label: string; meaning: string; enabled: boolean; default: boolean; changed_by: string; reason: string; changed_at: string | null }

const route = useRoute()
const router = useRouter()
const section = computed(() => (route.params.section as string) || 'health')
const caseId = computed(() => (route.params.id as string) || '')

const SECTIONS = [
  ['health', 'Health'], ['backups', 'Backups'], ['repairs', 'Repairs'], ['controls', 'Controls'], ['incidents', 'Incidents'],
  ['tickets', 'Tickets'], ['errors', 'Errors'], ['security', 'Security'], ['email', 'Email'], ['audit', 'Audit'],
  ['performance', 'Performance'], ['resources', 'Resources'],
] as const

const STATUS_LABEL: Record<Status, string> = {
  operational: 'Operational', degraded: 'Degraded', critical: 'Critical', offline: 'Offline',
  unknown: 'Unknown', not_configured: 'Not configured',
}
const pillFor = (s: string) => (s === 'operational' ? '' : s === 'degraded' || s === 'unknown' ? 'warn'
  : s === 'not_configured' ? 'neutral' : 'danger')

const error = ref('')
const notice = ref('')
const busy = ref(false)
const data = ref<Record<string, any>>({})
let timer: number | undefined

function fail(e: unknown, fallback: string) {
  error.value = e instanceof ApiError ? e.message : fallback
}

async function load() {
  error.value = ''
  try {
    const s = section.value
    if (s === 'health') data.value.overview = await api.get('/it/overview')
    if (s === 'repairs') {
      const [checks, repairs] = await Promise.all([api.get('/it/integrity'), api.get('/it/repairs')])
      data.value.integrity = checks
      data.value.repairs = repairs
    }
    if (s === 'controls') data.value.controls = await api.get('/it/controls')
    if (s === 'incidents') {
      data.value.incidents = await api.get('/it/incidents')
      data.value.incident = caseId.value ? await api.get(`/it/incidents/${caseId.value}`) : null
    }
    if (s === 'tickets') {
      data.value.tickets = await api.get('/it/tickets')
      data.value.ticket = caseId.value ? await api.get(`/it/tickets/${caseId.value}`) : null
    }
    if (s === 'errors') data.value.errors = await api.get(`/it/errors?show=${errorFilter.value}`)
    if (s === 'security') data.value.security = await api.get(`/it/security?show=${securityFilter.value}`)
    if (s === 'audit') data.value.audit = await api.get('/it/audit')
    if (s === 'email') data.value.email = await api.get('/it/email')
    if (s === 'resources') data.value.resources = await api.get('/it/resources')
    if (s === 'performance') {
      data.value.performance = await api.get(`/it/performance?minutes=${perfMinutes.value}`)
      data.value.jobs = await api.get(`/it/jobs?status=${jobFilter.value}`)
      data.value.receiptDiag = await api.get('/it/receipts')
      data.value.authDiag = await api.get('/it/auth')
    }
  } catch (e) {
    fail(e, 'Could not load this section.')
  }
}

// ---- performance ----
const perfMinutes = ref(60)
// ---- background jobs (1.48.0) ----
const jobFilter = ref('')
async function jobAction(id: string, action: 'retry' | 'cancel') {
  busy.value = true
  try {
    await api.post(`/it/jobs/${id}/${action}`)
    data.value.jobs = await api.get(`/it/jobs?status=${jobFilter.value}`)
  } catch (e) {
    fail(e, action === 'retry' ? 'The job could not be retried.' : 'The job could not be cancelled.')
  } finally {
    busy.value = false
  }
}
async function reloadJobs() {
  try { data.value.jobs = await api.get(`/it/jobs?status=${jobFilter.value}`) } catch (e) { fail(e, 'Could not load the jobs.') }
}
const JOB_NAMES: Record<string, string> = { receipt_email: 'Customer receipt email' }
const secs = (v: number | null | undefined) => (v === null || v === undefined ? '—' : v >= 120 ? `${Math.round(v / 60)} min` : `${v} s`)
const ms = (v: number | null | undefined) => (v === null || v === undefined ? '—' : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`)

// ---- health ----
const diagnostics = ref<{ ran_at: string; seconds: number; results: Check[] } | null>(null)
async function runDiagnostics() {
  busy.value = true
  try {
    diagnostics.value = await api.post('/it/diagnostics')
  } catch (e) {
    fail(e, 'Diagnostics did not run.')
  } finally {
    busy.value = false
  }
}
const needsAttention = computed(() => (diagnostics.value?.results ?? []).filter((r) => r.status !== 'operational'))

// ---- repairs ----
const chosen = ref<any>(null)
const preview = ref<{ affected: number; items: { ref: string; detail: string }[] } | null>(null)
const repairForm = ref({ reason: '', email: '', password: '' })
async function choose(r: any) {
  chosen.value = r
  preview.value = null
  repairForm.value = { reason: '', email: '', password: '' }
  if (!r.needs_email) await previewRepair()
}
async function previewRepair() {
  if (!chosen.value) return
  try {
    preview.value = await api.post(`/it/repairs/${chosen.value.key}/preview`, { reason: 'preview', email: repairForm.value.email || null })
  } catch (e) {
    fail(e, 'Could not preview.')
  }
}
async function runRepair() {
  busy.value = true
  error.value = ''
  try {
    const r = await api.post<{ status: string; result: string; verification: string }>(`/it/repairs/${chosen.value.key}/run`, {
      reason: repairForm.value.reason, email: repairForm.value.email || null, password: repairForm.value.password || null,
    })
    notice.value = `${chosen.value.label}: ${r.status}. ${r.result} ${r.verification}`
    chosen.value = null
    await load()
  } catch (e) {
    fail(e, 'The repair did not run.')
  } finally {
    busy.value = false
  }
}

// ---- controls ----
const switching = ref<Control | null>(null)
const controlForm = ref({ reason: '', password: '' })
async function setControl() {
  if (!switching.value) return
  busy.value = true
  try {
    data.value.controls = await api.post(`/it/controls/${switching.value.key}`, {
      enabled: !switching.value.enabled, reason: controlForm.value.reason, password: controlForm.value.password,
    })
    notice.value = `${switching.value.label} is now ${!switching.value.enabled ? 'on' : 'off'}. The owners have been told.`
    switching.value = null
    controlForm.value = { reason: '', password: '' }
  } catch (e) {
    fail(e, 'The control was not changed.')
  } finally {
    busy.value = false
  }
}

// ---- incidents and tickets ----
const newIncident = ref({ open: false, title: '', service: '', severity: 'medium', impact: '' })
async function openIncident() {
  busy.value = true
  try {
    const i = await api.post<{ id: string }>('/it/incidents', newIncident.value)
    newIncident.value = { open: false, title: '', service: '', severity: 'medium', impact: '' }
    router.push(`/it/incidents/${i.id}`)
  } catch (e) {
    fail(e, 'Could not open the incident.')
  } finally {
    busy.value = false
  }
}
const edit = ref<Record<string, string>>({})
watch(() => [data.value.incident?.id, data.value.ticket?.id], () => {
  const c = data.value.incident ?? data.value.ticket
  edit.value = c ? { status: c.status, severity: c.severity ?? '', priority: c.priority ?? '', assigned_to: c.assigned_to,
    root_cause: c.root_cause ?? '', resolution: c.resolution ?? '', prevention: c.prevention ?? '', note: '',
    incident_id: c.incident_id ?? '' } : {}
})
async function saveCase(kind: 'incidents' | 'tickets') {
  const c = kind === 'incidents' ? data.value.incident : data.value.ticket
  busy.value = true
  try {
    const body: Record<string, string | null> = { ...edit.value }
    if (kind === 'incidents') { delete body.priority; delete body.incident_id } else {
      delete body.severity; delete body.root_cause; delete body.prevention
      if (!body.incident_id) body.incident_id = null
    }
    const updated = await api.patch(`/it/${kind}/${c.id}`, body)
    if (kind === 'incidents') data.value.incident = updated
    else data.value.ticket = updated
    edit.value.note = ''
    notice.value = 'Saved.'
    data.value[kind] = await api.get(`/it/${kind}`)
  } catch (e) {
    fail(e, 'Could not save.')
  } finally {
    busy.value = false
  }
}

// ---- errors and security ----
const errorFilter = ref('new')
const securityFilter = ref('open')
async function resolveError(id: string) {
  await api.post(`/it/errors/${id}/resolve`)
  await load()
}
const reviewing = ref<string>('')
const reviewNote = ref('')
async function review(id: string) {
  try {
    await api.post(`/it/security/${id}/review`, { note: reviewNote.value })
    reviewing.value = ''
    reviewNote.value = ''
    await load()
  } catch (e) {
    fail(e, 'Could not save the review.')
  }
}

const provider = ref<{ reachable: boolean | null; key_valid: boolean | null; sender_known: boolean | null; detail: string } | null>(null)

async function checkProvider() {
  busy.value = true
  try {
    provider.value = await api.post('/it/email/provider-check')
  } catch (e) {
    fail(e, 'Could not check the email provider.')
  } finally {
    busy.value = false
  }
}

async function checkDelivery() {
  busy.value = true
  try {
    const r = await api.post<{ checked: number; changed: number }>('/it/email/check-delivery')
    notice.value = r.checked ? `Asked Brevo about ${r.checked} message${r.checked === 1 ? '' : 's'}; ${r.changed} updated.` : 'Nothing is waiting for a delivery result.'
    await load()
  } catch (e) {
    fail(e, 'Could not check delivery.')
  } finally {
    busy.value = false
  }
}

// What each delivery state means, in words IT can act on.
const DELIVERY: Record<string, [string, string]> = {
  queued: ['Queued', 'neutral'], accepted: ['Accepted by Brevo', 'neutral'], delivered: ['Delivered', ''],
  deferred: ['Delayed, retrying', 'warn'], bounced: ['Bounced', 'danger'], blocked: ['Blocked', 'danger'],
  spam: ['Marked as spam', 'danger'], invalid: ['Address not valid', 'danger'], failed: ['Not sent', 'danger'],
  skipped: ['Not sent (email off)', 'neutral'], written: ['Written to file (test)', 'neutral'],
}
const FAILURE: Record<string, string> = {
  provider_auth: 'Brevo refused the API key', sender_not_valid: 'Sender address not set up in Brevo',
  rate_limited: 'Brevo rate limit', account_limit: 'Brevo plan limit reached', provider_error: 'Brevo error',
  provider_rejected: 'Brevo refused the message', network: 'Could not reach Brevo', not_configured: 'Email is not set up',
  bounced: 'Mailbox does not exist or refused it', blocked: 'Blocked by Brevo (earlier bounce or complaint)',
  spam: 'Recipient marked it as spam', invalid: 'Address not valid', smtp: 'Mail server refused it', unknown: 'Unknown',
}

async function testEmail() {
  busy.value = true
  try {
    const r = await api.post<{ ok: boolean; detail: string }>('/it/email/test')
    if (r.ok) notice.value = r.detail
    else error.value = r.detail
    await load()
  } catch (e) {
    fail(e, 'The test email was not sent.')
  } finally {
    busy.value = false
  }
}

const SEVERITY_CLASS: Record<string, string> = { info: 'neutral', low: 'neutral', medium: 'warn', high: 'danger', critical: 'danger' }

watch(() => route.fullPath, () => {
  notice.value = ''
  load()
}, { immediate: true })
onMounted(() => {
  timer = window.setInterval(() => {
    if (section.value === 'health') load()
  }, 60000)
})
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <AppShell>
    <div class="home-head">
      <div>
        <h1>IT Operations Centre</h1>
        <p class="lead">Keeping the system running. No money, pay or prices here.</p>
      </div>
      <div class="actions">
        <button class="btn-primary" :disabled="busy" @click="router.push('/it'); runDiagnostics()">
          <Icon name="settings" :size="18" /> {{ busy ? 'Checking…' : 'Run diagnostics' }}
        </button>
      </div>
    </div>

    <nav class="itnav" aria-label="IT workspace">
      <RouterLink v-for="[key, label] in SECTIONS" :key="key" :to="key === 'health' ? '/it' : `/it/${key}`" :class="{ on: section === key }">{{ label }}</RouterLink>
    </nav>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="ok">{{ notice }}</p>

    <BackupsPanel v-if="section === 'backups'" />

    <!-- ================= health ================= -->
    <template v-if="section === 'health' && data.overview">
      <section class="card home-banner" :class="data.overview.overall === 'operational' ? 'good' : 'warn'">
        <span class="home-dot" :class="{ warn: data.overview.overall !== 'operational' }" />
        <div class="text">
          <b>{{ data.overview.overall === 'operational' ? 'Everything checked is working' : data.overview.overall === 'critical' ? 'Something needs fixing now' : 'Working, with things to look at' }}</b>
          <span>Version {{ data.overview.version }} · {{ data.overview.environment === 'demo' ? 'test system' : data.overview.environment }} · up {{ data.overview.uptime_minutes }} min · checked {{ clock(data.overview.server_time) }}</span>
        </div>
      </section>

      <div class="kpis">
        <RouterLink to="/it/errors" class="kpi"><span class="kpi-label">Errors, last 24 h</span><span class="kpi-value">{{ data.overview.counts.errors_24h }}</span><span class="kpi-sub">{{ data.overview.counts.error_groups_open }} kinds not resolved</span></RouterLink>
        <RouterLink to="/it/security" class="kpi"><span class="kpi-label">Security events open</span><span class="kpi-value" :class="{ bad: data.overview.counts.security_high }">{{ data.overview.counts.security_open }}</span><span class="kpi-sub">{{ data.overview.counts.security_high }} high or critical</span></RouterLink>
        <RouterLink to="/devices" class="kpi"><span class="kpi-label">Tills for offline use</span><span class="kpi-value">See all</span><span class="kpi-sub">Health, waiting sales, passes</span></RouterLink>
        <RouterLink to="/it/incidents" class="kpi"><span class="kpi-label">Incidents open</span><span class="kpi-value">{{ data.overview.counts.incidents_open }}</span><span class="kpi-sub">{{ data.overview.counts.tickets_open }} tickets open</span></RouterLink>
        <div class="kpi"><span class="kpi-label">Signed in now</span><span class="kpi-value">{{ data.overview.counts.sessions_open }}</span><span class="kpi-sub">devices with an open session</span></div>
      </div>

      <section class="card">
        <div class="card-head"><h3>Services</h3><span class="muted small">Each measured just now</span></div>
        <ul class="checks">
          <li v-for="c in data.overview.checks" :key="c.key">
            <span class="pill" :class="pillFor(c.status)">{{ STATUS_LABEL[c.status as Status] }}</span>
            <div><b>{{ c.label }}</b><p class="sub">{{ c.detail }}</p></div>
          </li>
        </ul>
      </section>

      <section v-if="data.overview.controls.some((c: Control) => c.enabled !== c.default)" class="card home-banner warn">
        <Icon name="alert" :size="22" />
        <div class="text">
          <b>An emergency control is in use</b>
          <span v-for="c in data.overview.controls.filter((c: Control) => c.enabled !== c.default)" :key="c.key">{{ c.label }}: {{ c.enabled ? 'on' : 'off' }}, by {{ c.changed_by }} ({{ c.reason }})</span>
        </div>
        <RouterLink to="/it/controls" class="btn-outline">Controls</RouterLink>
      </section>

      <section v-if="diagnostics" class="card">
        <div class="card-head">
          <h3>Diagnostics</h3>
          <span class="muted small">{{ diagnostics.results.length }} checks in {{ diagnostics.seconds }} s · {{ clock(diagnostics.ran_at) }}</span>
        </div>
        <p v-if="!needsAttention.length" class="home-empty">Every check passed.</p>
        <ul class="checks">
          <li v-for="c in needsAttention" :key="c.key">
            <span class="pill" :class="pillFor(c.status)">{{ STATUS_LABEL[c.status] }}</span>
            <div><b>{{ c.label }}</b><p class="sub">{{ c.detail }}</p></div>
            <RouterLink v-if="c.repair" to="/it/repairs" class="small">Repair</RouterLink>
          </li>
        </ul>
        <details class="passed"><summary>{{ diagnostics.results.length - needsAttention.length }} passed</summary>
          <ul class="checks"><li v-for="c in diagnostics.results.filter((r) => r.status === 'operational')" :key="c.key">
            <span class="pill">Operational</span><div><b>{{ c.label }}</b><p class="sub">{{ c.detail }}</p></div></li></ul>
        </details>
      </section>
    </template>

    <!-- ================= repairs ================= -->
    <template v-if="section === 'repairs' && data.repairs">
      <section class="card">
        <div class="card-head"><h3>Integrity checks</h3><span class="muted small">Read only. Nothing changes until you run a repair.</span></div>
        <ul class="checks">
          <li v-for="c in data.integrity" :key="c.key">
            <span class="pill" :class="pillFor(c.status)">{{ c.count ? `${c.count}${c.more ? '+' : ''} found` : 'None' }}</span>
            <div>
              <b>{{ c.label }}</b>
              <p class="sub">{{ c.meaning }}</p>
              <p v-if="c.examples.length" class="sub mono">{{ c.examples.map((e: any) => e.ref).join(', ') }}</p>
            </div>
          </li>
        </ul>
      </section>

      <section class="card">
        <div class="card-head"><h3>Repairs</h3><span class="muted small">A fixed list. Each is checked afterwards and recorded.</span></div>
        <ul class="repairs">
          <li v-for="r in data.repairs.repairs" :key="r.key">
            <div>
              <b>{{ r.label }}</b> <span class="pill" :class="r.risk === 'low' ? 'neutral' : 'warn'">{{ r.risk }} risk</span>
              <p class="sub">{{ r.does }} Touches: {{ r.touches }}.</p>
            </div>
            <button class="btn-outline btn-sm" :disabled="r.pending === 0" @click="choose(r)">
              {{ r.pending === null ? 'Prepare' : r.pending === 0 ? 'Nothing to do' : `Prepare (${r.pending})` }}
            </button>
          </li>
        </ul>
        <div class="unavailable">
          <b>Not available from here</b>
          <p v-for="n in data.repairs.not_available" :key="n.label" class="sub">{{ n.label }}: {{ n.why }}</p>
        </div>
      </section>

      <form v-if="chosen" class="card ask" @submit.prevent="runRepair">
        <b>{{ chosen.label }}</b>
        <p class="sub">{{ chosen.does }}</p>
        <label v-if="chosen.needs_email" class="field">Account email
          <span class="row"><input v-model="repairForm.email" class="input" type="email" required /><button type="button" class="btn-ghost btn-sm" @click="previewRepair">Check</button></span>
        </label>
        <div v-if="preview" class="preview">
          <b>Will touch {{ preview.affected }} record{{ preview.affected === 1 ? '' : 's' }}</b>
          <ul><li v-for="(i, n) in preview.items.slice(0, 12)" :key="n">{{ i.ref }} <span class="muted">· {{ i.detail }}</span></li></ul>
          <p v-if="preview.affected > 12" class="muted small">…and {{ preview.affected - 12 }} more</p>
        </div>
        <label class="field">Why (kept in the record)
          <input v-model="repairForm.reason" class="input" minlength="5" maxlength="300" required placeholder="e.g. Ticket TKT0003: sales missing from the books" />
        </label>
        <label v-if="chosen.needs_password" class="field">Your password
          <input v-model="repairForm.password" class="input" type="password" required />
        </label>
        <div class="row">
          <button class="btn-primary btn-sm" :disabled="busy || repairForm.reason.trim().length < 5 || (chosen.needs_email && !preview)">{{ busy ? 'Running…' : 'Run repair' }}</button>
          <button type="button" class="btn-ghost btn-sm" @click="chosen = null">Cancel</button>
        </div>
      </form>

      <section class="card">
        <div class="card-head"><h3>Repair history</h3></div>
        <p v-if="!data.repairs.history.length" class="home-empty">No repairs run yet.</p>
        <ul class="home-list">
          <li v-for="h in data.repairs.history" :key="h.id">
            <div><b>{{ h.label }}</b> <span class="muted">· {{ h.by }}, {{ clock(h.at) }}</span>
              <p class="sub">{{ h.reason }}. {{ h.result }} {{ h.verification }}</p></div>
            <span class="pill" :class="h.status === 'succeeded' ? '' : h.status === 'partial' ? 'warn' : 'danger'">{{ h.status }}</span>
          </li>
        </ul>
      </section>
    </template>

    <!-- ================= controls ================= -->
    <template v-if="section === 'controls' && data.controls">
      <p class="info-note">These change what everyone at the restaurant can do. Each needs your password and a reason, and both owners are told.
        Payments already taken can always be matched, and nothing already saved is thrown away.</p>
      <section v-for="c in data.controls" :key="c.key" class="card control" :class="{ changed: c.enabled !== c.default }">
        <div>
          <b>{{ c.label }}</b> <span class="pill" :class="c.enabled !== c.default ? 'danger' : ''">{{ c.enabled ? 'On' : 'Off' }}</span>
          <p class="sub">{{ c.meaning }}</p>
          <p v-if="c.changed_by" class="sub">Last changed by {{ c.changed_by }}, {{ clock(c.changed_at) }}: {{ c.reason }}</p>
        </div>
        <button v-if="session.can('it.control')" class="btn-sm" :class="c.enabled !== c.default ? 'btn-primary' : 'btn-danger'"
                @click="switching = c; controlForm = { reason: '', password: '' }">
          {{ c.enabled ? 'Switch off' : 'Switch on' }}
        </button>
      </section>
      <form v-if="switching" class="card ask" @submit.prevent="setControl">
        <b>{{ switching.label }}: switch {{ switching.enabled ? 'off' : 'on' }}</b>
        <label class="field">Why <input v-model="controlForm.reason" class="input" minlength="5" required placeholder="e.g. MTN network down since 12:10" /></label>
        <label class="field">Your password <input v-model="controlForm.password" class="input" type="password" required /></label>
        <div class="row">
          <button class="btn-primary btn-sm" :disabled="busy">Confirm</button>
          <button type="button" class="btn-ghost btn-sm" @click="switching = null">Cancel</button>
        </div>
      </form>
    </template>

    <!-- ================= incidents ================= -->
    <template v-if="section === 'incidents' && data.incidents">
      <div class="split">
        <div class="col">
          <section class="card">
            <div class="card-head"><h3>Incidents</h3><button class="btn-outline btn-sm" @click="newIncident.open = !newIncident.open">Open an incident</button></div>
            <form v-if="newIncident.open" class="ask" @submit.prevent="openIncident">
              <input v-model="newIncident.title" class="input" placeholder="What is wrong" minlength="4" required />
              <div class="row">
                <input v-model="newIncident.service" class="input" placeholder="Service, e.g. Till" />
                <select v-model="newIncident.severity" class="input"><option v-for="s in ['info', 'low', 'medium', 'high', 'critical']" :key="s">{{ s }}</option></select>
              </div>
              <input v-model="newIncident.impact" class="input" placeholder="Effect on the restaurant" />
              <button class="btn-primary btn-sm" :disabled="busy">Open</button>
            </form>
            <p v-if="!data.incidents.length" class="home-empty">No incidents recorded.</p>
            <ul class="home-list">
              <li v-for="i in data.incidents" :key="i.id" :class="{ sel: i.id === caseId }">
                <RouterLink :to="`/it/incidents/${i.id}`" class="rowlink">
                  <div><b>{{ i.number }}</b> {{ i.title }}<p class="sub">{{ i.service || 'No service' }} · {{ clock(i.detected_at) }}</p></div>
                  <span class="right-col"><span class="pill" :class="SEVERITY_CLASS[i.severity]">{{ i.severity }}</span><span class="small muted">{{ i.status }}</span></span>
                </RouterLink>
              </li>
            </ul>
          </section>
        </div>
        <div v-if="data.incident" class="col">
          <section class="card case">
            <div class="card-head"><h3>{{ data.incident.number }} · {{ data.incident.title }}</h3></div>
            <p class="sub">Opened by {{ data.incident.reported_by }}, {{ clock(data.incident.detected_at) }}. {{ data.incident.impact }}</p>
            <div class="row">
              <label class="field">Status <select v-model="edit.status" class="input"><option v-for="s in ['open', 'investigating', 'repairing', 'monitoring', 'resolved', 'closed']" :key="s">{{ s }}</option></select></label>
              <label class="field">Severity <select v-model="edit.severity" class="input"><option v-for="s in ['info', 'low', 'medium', 'high', 'critical']" :key="s">{{ s }}</option></select></label>
              <label class="field">Assigned to <input v-model="edit.assigned_to" class="input" /></label>
            </div>
            <label class="field">Root cause <textarea v-model="edit.root_cause" class="input" rows="2" /></label>
            <label class="field">What fixed it <textarea v-model="edit.resolution" class="input" rows="2" /></label>
            <label class="field">How to stop it happening again <textarea v-model="edit.prevention" class="input" rows="2" /></label>
            <label class="field">Add a note <textarea v-model="edit.note" class="input" rows="2" placeholder="Diagnostics, what you tried, what you saw" /></label>
            <button class="btn-primary btn-sm" :disabled="busy" @click="saveCase('incidents')">Save</button>
            <ul class="timeline"><li v-for="(n, k) in data.incident.notes" :key="k"><b>{{ n.by }}</b> <span class="muted small">{{ clock(n.at) }}</span><p>{{ n.note }}</p></li></ul>
          </section>
        </div>
      </div>
    </template>

    <!-- ================= tickets ================= -->
    <template v-if="section === 'tickets' && data.tickets">
      <div class="split">
        <div class="col">
          <section class="card">
            <div class="card-head"><h3>Problems reported</h3></div>
            <p v-if="!data.tickets.length" class="home-empty">Nobody has reported a problem.</p>
            <ul class="home-list">
              <li v-for="t in data.tickets" :key="t.id" :class="{ sel: t.id === caseId }">
                <RouterLink :to="`/it/tickets/${t.id}`" class="rowlink">
                  <div><b>{{ t.number }}</b> {{ t.description.slice(0, 70) }}<p class="sub">{{ t.reporter }} · {{ t.module || 'general' }} · {{ ago(t.created_at) }}</p></div>
                  <span class="right-col"><span class="pill" :class="t.priority === 'urgent' || t.priority === 'high' ? 'danger' : 'neutral'">{{ t.priority }}</span><span class="small muted">{{ t.status }}</span></span>
                </RouterLink>
              </li>
            </ul>
          </section>
        </div>
        <div v-if="data.ticket" class="col">
          <section class="card case">
            <div class="card-head"><h3>{{ data.ticket.number }}</h3></div>
            <p>{{ data.ticket.description }}</p>
            <p class="sub">{{ data.ticket.reporter }} · {{ data.ticket.device }} · version {{ data.ticket.app_version }}<template v-if="data.ticket.page"> · on {{ data.ticket.page }}</template><template v-if="data.ticket.error_reference"> · error ref {{ data.ticket.error_reference }}</template></p>
            <div class="row">
              <label class="field">Status <select v-model="edit.status" class="input"><option v-for="s in ['new', 'investigating', 'waiting', 'resolved', 'closed']" :key="s">{{ s }}</option></select></label>
              <label class="field">Priority <select v-model="edit.priority" class="input"><option v-for="s in ['low', 'normal', 'high', 'urgent']" :key="s">{{ s }}</option></select></label>
              <label class="field">Assigned to <input v-model="edit.assigned_to" class="input" /></label>
            </div>
            <label class="field">Part of incident
              <select v-model="edit.incident_id" class="input"><option value="">None</option><option v-for="i in (data.incidents ?? [])" :key="i.id" :value="i.id">{{ i.number }} {{ i.title }}</option></select>
            </label>
            <label class="field">What was done <textarea v-model="edit.resolution" class="input" rows="2" /></label>
            <label class="field">Message to {{ data.ticket.reporter }} <textarea v-model="edit.note" class="input" rows="2" placeholder="They see this on their profile" /></label>
            <button class="btn-primary btn-sm" :disabled="busy" @click="saveCase('tickets')">Save</button>
            <ul class="timeline"><li v-for="(n, k) in data.ticket.notes" :key="k"><b>{{ n.by }}</b> <span class="muted small">{{ clock(n.at) }}</span><p>{{ n.note }}</p></li></ul>
          </section>
        </div>
      </div>
    </template>

    <!-- ================= errors ================= -->
    <template v-if="section === 'errors' && data.errors">
      <div class="row filters">
        <button v-for="f in ['new', 'resolved', 'all']" :key="f" class="chip" :aria-pressed="errorFilter === f" @click="errorFilter = f; load()">{{ f === 'new' ? 'Not resolved' : f === 'all' ? 'All' : 'Resolved' }}</button>
      </div>
      <section class="card">
        <p v-if="!data.errors.length" class="home-empty">No errors here.</p>
        <ul class="home-list">
          <li v-for="e in data.errors" :key="e.id">
            <div>
              <b>{{ e.kind }}</b> <span class="muted">· {{ e.method }} {{ e.path }} · {{ e.count }}×</span>
              <p class="sub mono">{{ e.message }}</p>
              <p class="sub">{{ e.where }} · first {{ clock(e.first_seen) }}, last {{ ago(e.last_seen).toLowerCase() }} · reference {{ e.reference }} · version {{ e.version }}</p>
            </div>
            <button v-if="e.status === 'new'" class="btn-ghost btn-sm" @click="resolveError(e.id)">Mark resolved</button>
            <span v-else class="pill">Resolved</span>
          </li>
        </ul>
        <p class="muted small note">Messages are cleaned of passwords, tokens and addresses before they are kept. The full trace is in logs\server.log on the server.</p>
      </section>
    </template>

    <!-- ================= security ================= -->
    <template v-if="section === 'security' && data.security">
      <p class="info-note">An event is something to look at, not proof that anyone did wrong. Most refusals are a wrong click.</p>
      <div class="row filters">
        <button v-for="f in ['open', 'reviewed', 'all']" :key="f" class="chip" :aria-pressed="securityFilter === f" @click="securityFilter = f; load()">{{ f === 'open' ? 'To review' : f === 'all' ? 'All' : 'Reviewed' }}</button>
      </div>
      <section class="card">
        <p v-if="!data.security.length" class="home-empty">Nothing to review.</p>
        <ul class="home-list">
          <li v-for="s in data.security" :key="s.id">
            <div>
              <b>{{ s.name || s.kind.replaceAll('_', ' ') }}</b> <span class="pill" :class="SEVERITY_CLASS[s.severity]">{{ s.severity }}</span>
              <p class="sub">{{ s.detail }}<template v-if="s.account"> · {{ s.account }}</template><template v-if="s.ip"> · {{ s.ip }}</template><template v-if="s.path"> · {{ s.path }}</template> · {{ clock(s.at) }}</p>
              <p v-if="s.note" class="sub">Reviewed by {{ s.reviewed_by }}: {{ s.note }}</p>
              <form v-if="reviewing === s.id" class="row" @submit.prevent="review(s.id)">
                <input v-model="reviewNote" class="input" placeholder="What you found" minlength="3" required />
                <button class="btn-primary btn-sm">Save</button>
              </form>
            </div>
            <button v-if="s.status === 'open' && reviewing !== s.id" class="btn-ghost btn-sm" @click="reviewing = s.id; reviewNote = ''">Review</button>
          </li>
        </ul>
      </section>
    </template>

    <!-- ================= email ================= -->
    <template v-if="section === 'email' && data.email">
      <section class="card home-banner" :class="data.email.status.configured ? 'good' : 'warn'">
        <span class="home-dot" :class="{ warn: !data.email.status.configured }" />
        <div class="text">
          <b>{{ data.email.status.configured ? `Email is set up (${data.email.status.mode})` : 'Email is not set up' }}</b>
          <span v-if="data.email.status.configured">Sending through {{ data.email.status.host }} as {{ data.email.status.from }}.</span>
          <span v-else>Set EMAIL_MODE, the Brevo key and EMAIL_FROM on the server. Until then, codes and alerts stay inside the system.</span>
          <span v-if="data.email.status.test_recipient" class="sub">Sandbox: mail for made-up test addresses goes to {{ data.email.status.test_recipient }}. Real addresses are never redirected.</span>
        </div>
      </section>

      <section class="card">
        <div class="card-head"><h3>Provider</h3><span class="muted small">Checks the key and the sender. Sends nothing.</span></div>
        <div class="email-checks">
          <button class="btn-outline btn-sm" :disabled="busy || !data.email.status.configured" @click="checkProvider">Check connection</button>
          <button class="btn-outline btn-sm" :disabled="busy || !data.email.status.configured" @click="testEmail">Send me a test email</button>
          <button class="btn-outline btn-sm" :disabled="busy || !data.email.status.configured" @click="checkDelivery">Check delivery</button>
        </div>
        <ul v-if="provider" class="email-facts">
          <li><span>Brevo reachable</span><b :class="provider.reachable ? 'ok' : 'bad'">{{ provider.reachable === null ? 'Not checked' : provider.reachable ? 'Yes' : 'No' }}</b></li>
          <li><span>API key accepted</span><b :class="provider.key_valid ? 'ok' : 'bad'">{{ provider.key_valid === null ? 'Not checked' : provider.key_valid ? 'Yes' : 'No' }}</b></li>
          <li><span>Sender set up</span><b :class="provider.sender_known ? 'ok' : 'bad'">{{ provider.sender_known === null ? 'Not checked' : provider.sender_known ? 'Yes' : 'No' }}</b></li>
          <li class="wide"><span>{{ provider.detail }}</span></li>
        </ul>
        <p class="muted small">The test email goes only to your own confirmed address, at most three in ten minutes, and contains no code or link.</p>
      </section>

      <section class="card">
        <div class="card-head"><h3>Last 7 days</h3><span class="muted small">"Accepted" means Brevo took it. Only Brevo's own report makes it "Delivered".</span></div>
        <ul class="email-facts">
          <li><span>Accepted by Brevo</span><b>{{ data.email.summary.sent_7d }}</b></li>
          <li><span>Delivered</span><b class="ok">{{ data.email.summary.delivered_7d }}</b></li>
          <li><span>Waiting for a result</span><b>{{ data.email.summary.awaiting_7d }}</b></li>
          <li><span>Failed or bounced</span><b :class="data.email.summary.failed_7d ? 'bad' : ''">{{ data.email.summary.failed_7d }}</b></li>
          <li><span>Password reset failures</span><b :class="data.email.summary.reset_failures ? 'bad' : ''">{{ data.email.summary.reset_failures }}</b></li>
          <li><span>Sign-in code failures</span><b :class="data.email.summary.code_failures ? 'bad' : ''">{{ data.email.summary.code_failures }}</b></li>
          <li><span>Address confirmation failures</span><b :class="data.email.summary.verify_failures ? 'bad' : ''">{{ data.email.summary.verify_failures }}</b></li>
          <li><span>Email change failures</span><b :class="data.email.summary.change_failures ? 'bad' : ''">{{ data.email.summary.change_failures }}</b></li>
        </ul>
      </section>

      <section class="card">
        <div class="card-head"><h3>Recent emails</h3><span class="muted small">Who, why and what happened. Never the code or link.</span></div>
        <p v-if="!data.email.messages.length" class="home-empty">Nothing sent yet.</p>
        <ul class="home-list">
          <li v-for="m in data.email.messages" :key="m.id">
            <div><b>{{ m.subject }}</b> <span class="muted">· to {{ m.to }}<template v-if="m.redirected"> (sandbox inbox)</template> · {{ clock(m.at) }}<template v-if="m.ms"> · {{ (m.ms / 1000).toFixed(1) }} s</template><template v-if="m.attempts > 1"> · {{ m.attempts }} tries</template></span>
              <p v-if="m.failure" class="sub">{{ FAILURE[m.failure] ?? m.failure }}</p>
              <p v-if="m.error" class="sub mono">{{ m.error }}</p>
              <p class="sub mono muted">Ref {{ m.correlation_id || '—' }}<template v-if="m.message_id"> · Brevo {{ m.message_id }}</template></p></div>
            <span class="pill" :class="(DELIVERY[m.delivery] ?? [m.delivery, 'neutral'])[1]">{{ (DELIVERY[m.delivery] ?? [m.delivery])[0] }}</span>
          </li>
        </ul>
      </section>
    </template>

    <!-- ================= audit ================= -->
    <section v-if="section === 'audit' && data.audit" class="card">
      <div class="card-head"><h3>Technical and security record</h3><span class="muted small">Cannot be changed or deleted, by anyone</span></div>
      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>When</th><th>Who</th><th>What</th><th>Detail</th></tr></thead>
          <tbody><tr v-for="(a, k) in data.audit" :key="k"><td class="nowrap">{{ clock(a.at) }}</td><td>{{ a.actor }}</td><td>{{ a.action }}</td><td>{{ a.detail }}</td></tr></tbody>
        </table>
      </div>
    </section>

    <!-- ================= performance ================= -->
    <template v-if="section === 'performance' && data.performance">
      <section class="card">
        <div class="card-head"><h3>Response times</h3>
          <select v-model.number="perfMinutes" aria-label="Period" @change="load">
            <option :value="15">Last 15 minutes</option><option :value="60">Last hour</option>
            <option :value="360">Last 6 hours</option><option :value="1440">Last day</option>
          </select>
        </div>
        <p class="muted small">Measured by the server for every request it answered since it last started
          ({{ data.performance.uptime_minutes }} min ago). Time spent on the phone's network is not included.</p>
      </section>
      <div class="kpis">
        <div class="kpi"><span class="kpi-label">Typical (p50)</span><span class="kpi-value">{{ ms(data.performance.p50_ms) }}</span><span class="kpi-sub">{{ data.performance.requests }} requests</span></div>
        <div class="kpi"><span class="kpi-label">Slow (p95)</span><span class="kpi-value">{{ ms(data.performance.p95_ms) }}</span><span class="kpi-sub">p99 {{ ms(data.performance.p99_ms) }}</span></div>
        <div class="kpi"><span class="kpi-label">Database round trip</span><span class="kpi-value">{{ ms(data.performance.database_ms) }}</span><span class="kpi-sub">{{ data.performance.database_connections }} connections</span></div>
        <div class="kpi"><span class="kpi-label">Last start-up</span><span class="kpi-value">{{ data.performance.cold_start_seconds ?? '—' }} s</span><span class="kpi-sub">to the first answer</span></div>
        <div class="kpi"><span class="kpi-label">Email hand-over</span><span class="kpi-value">{{ ms(data.performance.email_provider_avg_ms) }}</span><span class="kpi-sub">{{ data.performance.email_sent_24h }} sent in 24 h</span></div>
        <div class="kpi"><span class="kpi-label">Errors / refused</span><span class="kpi-value">{{ data.performance.server_errors }} / {{ data.performance.refused }}</span><span class="kpi-sub">server errors / not allowed</span></div>
      </div>
      <section class="card">
        <div class="card-head"><h3>Slowest endpoints</h3></div>
        <table v-if="data.performance.slowest.length" class="table">
          <thead><tr><th>Endpoint</th><th class="num">Requests</th><th class="num">Average</th><th class="num">p95</th><th class="num">Slowest</th><th class="num">Errors</th></tr></thead>
          <tbody><tr v-for="e in data.performance.slowest" :key="e.endpoint">
            <td class="mono">{{ e.endpoint }}</td><td class="num">{{ e.count }}</td><td class="num">{{ ms(e.avg_ms) }}</td>
            <td class="num">{{ ms(e.p95_ms) }}</td><td class="num">{{ ms(e.max_ms) }}</td><td class="num">{{ e.errors + e.refused }}</td>
          </tr></tbody>
        </table>
        <p v-else class="muted">No requests in this period yet.</p>
        <p class="muted small note">{{ data.performance.plan_note }}</p>
      </section>

      <section v-if="data.performance.startup" class="card">
        <div class="card-head"><h3>Last start-up</h3></div>
        <p class="muted small">Measured by the server as it started. Loading the code is limited by the hosting plan's
          small CPU; the steps are the start-up work after that.</p>
        <table class="table">
          <tbody>
            <tr><td>Loading the code</td><td class="num">{{ data.performance.startup.code_load_s ?? '—' }} s</td></tr>
            <tr v-for="st in data.performance.startup.steps" :key="st.step"><td>{{ st.step }}</td><td class="num">{{ st.seconds }} s</td></tr>
            <tr><td><b>Start-up work in total</b></td><td class="num"><b>{{ data.performance.startup.startup_work_s ?? '—' }} s</b></td></tr>
          </tbody>
        </table>
      </section>

      <section v-if="data.jobs" class="card">
        <div class="card-head">
          <h3>Background jobs</h3>
          <select v-model="jobFilter" @change="reloadJobs">
            <option value="">All recent</option><option value="queued">Queued</option><option value="retrying">Retrying</option>
            <option value="processing">Processing</option><option value="failed">Failed</option><option value="done">Done</option>
          </select>
        </div>
        <div class="kpis">
          <div class="kpi"><span class="kpi-label">Waiting</span><span class="kpi-value">{{ (data.jobs.summary.counts.queued ?? 0) + (data.jobs.summary.counts.retrying ?? 0) }}</span><span class="kpi-sub">oldest {{ secs(data.jobs.summary.oldest_waiting_seconds) }}</span></div>
          <div class="kpi"><span class="kpi-label">Failed (24 h)</span><span class="kpi-value">{{ data.jobs.summary.failed_last_day }}</span></div>
          <div class="kpi"><span class="kpi-label">Interrupted</span><span class="kpi-value">{{ data.jobs.summary.interrupted }}</span><span class="kpi-sub">taken again automatically</span></div>
          <div class="kpi"><span class="kpi-label">Worker</span><span class="kpi-value">{{ data.jobs.summary.worker_running ? 'Running' : 'Stopped' }}</span></div>
        </div>
        <table v-if="data.jobs.jobs.length" class="table">
          <thead><tr><th>Job</th><th>Status</th><th class="num">Tries</th><th class="num">Waited</th><th class="num">Took</th><th>Problem</th><th></th></tr></thead>
          <tbody><tr v-for="j in data.jobs.jobs" :key="j.id">
            <td>{{ JOB_NAMES[j.kind] ?? j.kind }}<br /><small class="muted">{{ new Date(j.created_at).toLocaleString('en-ZM', { timeZone: 'Africa/Lusaka' }) }} · {{ j.requested_by }}</small></td>
            <td>{{ j.status_label }}</td><td class="num">{{ j.attempts }}/{{ j.max_attempts }}</td>
            <td class="num">{{ secs(j.waited_seconds) }}</td><td class="num">{{ j.took_seconds ?? '—' }}</td>
            <td class="mono small">{{ j.last_error }}</td>
            <td>
              <button v-if="['failed', 'retrying', 'queued'].includes(j.status)" class="btn-quiet btn-small" :disabled="busy" @click="jobAction(j.id, 'retry')">Retry now</button>
              <button v-if="['queued', 'retrying'].includes(j.status)" class="btn-quiet btn-small" :disabled="busy" @click="jobAction(j.id, 'cancel')">Cancel</button>
            </td>
          </tr></tbody>
        </table>
        <p v-else class="muted">No jobs.</p>
        <p class="muted small note">Jobs are kept in the database, so a restart or a deploy does not lose them. While the
          hosted server is asleep nothing runs; waiting jobs run when it wakes.</p>
      </section>

      <section v-if="data.receiptDiag" class="card">
        <div class="card-head"><h3>Customer receipts (7 days)</h3></div>
        <p>QR links made: <b>{{ data.receiptDiag.links.qr ?? 0 }}</b> · emails sent: <b>{{ data.receiptDiag.emails.done ?? 0 }}</b> ·
          waiting: <b>{{ (data.receiptDiag.emails.queued ?? 0) + (data.receiptDiag.emails.retrying ?? 0) }}</b> ·
          failed: <b>{{ data.receiptDiag.emails.failed ?? 0 }}</b></p>
        <p v-if="Object.keys(data.receiptDiag.failure_reasons).length" class="small">Why emails failed:
          <span v-for="(n, why) in data.receiptDiag.failure_reasons" :key="why" class="mono"> {{ why }} ×{{ n }}</span></p>
      </section>

      <section v-if="data.authDiag" class="card">
        <div class="card-head"><h3>Management sign-in (7 days)</h3></div>
        <p>Sign-ins: <span v-for="(n, how) in data.authDiag.sign_ins_by_method" :key="how" class="mono"> {{ how }} ×{{ n }}</span>
          · on a trusted device (no code): <b>{{ data.authDiag.sign_ins_on_remembered_device }}</b></p>
        <p>Quick sign-in: <b>{{ data.authDiag.passkeys.accounts_with }}</b> of {{ data.authDiag.passkeys.management_accounts }}
          management accounts set up ({{ data.authDiag.passkeys.active }} devices) · used {{ data.authDiag.events.passkey_used ?? 0 }} ·
          failed {{ data.authDiag.events.passkey_failed ?? 0 }} · added {{ data.authDiag.events.passkey_added ?? 0 }} · removed {{ data.authDiag.events.passkey_removed ?? 0 }}</p>
        <p>Trusted devices (limit {{ data.authDiag.trusted_devices.limit_days }} days): active <b>{{ data.authDiag.trusted_devices.active }}</b> ·
          expired {{ data.authDiag.trusted_devices.expired }} · removed {{ data.authDiag.trusted_devices.revoked }}</p>
        <p>Screen locks {{ data.authDiag.screen_locks }} · unlocks {{ data.authDiag.unlocks }} · locked now {{ data.authDiag.locked_now }} ·
          identity confirmations {{ data.authDiag.identity_confirmations }} · wrong passwords or codes {{ data.authDiag.events.failed_sign_in ?? 0 }} ·
          accounts locked out {{ data.authDiag.events.sign_in_locked ?? 0 }}</p>
        <p class="muted small note">Counts only: no names, addresses, secrets or fingerprints. Failed and locked counts include all accounts; the rest are management accounts.</p>
      </section>
    </template>

    <!-- ================= resources ================= -->
    <template v-if="section === 'resources' && data.resources">
      <div class="kpis">
        <div class="kpi"><span class="kpi-label">Database</span><span class="kpi-value">{{ data.resources.database_mb }} MB</span><span class="kpi-sub">{{ data.resources.connections }} connections</span></div>
        <div class="kpi"><span class="kpi-label">Photos and files</span><span class="kpi-value">{{ data.resources.uploads_mb }} MB</span></div>
        <div class="kpi"><span class="kpi-label">Server memory (peak)</span><span class="kpi-value">{{ data.resources.server_memory_mb ?? '—' }} MB</span><span class="kpi-sub">up {{ data.resources.uptime_minutes }} min</span></div>
      </div>
      <section class="card">
        <div class="card-head"><h3>Largest tables</h3></div>
        <ul class="home-list"><li v-for="t in data.resources.largest_tables" :key="t.table"><span class="mono">{{ t.table }}</span><b class="num">{{ t.rows.toLocaleString() }}</b></li></ul>
        <p class="muted small note">Python {{ data.resources.python }} on {{ data.resources.platform }} · version {{ data.resources.version }}. Hosting costs: {{ data.resources.hosting_costs }}</p>
      </section>
    </template>
  </AppShell>
</template>

<style scoped>
.itnav { display: flex; gap: .25rem; margin: 0 0 1rem; border-bottom: 1px solid var(--line); overflow-x: auto; scrollbar-width: thin; }
.itnav a { padding: .6rem .85rem; text-decoration: none; color: var(--muted); font-weight: 700; white-space: nowrap; border-bottom: 3px solid transparent; margin-bottom: -1px; }
.itnav a.on { color: var(--green-deep); border-bottom-color: var(--green); }
.ok { color: var(--green-deep); font-weight: 700; }
.kpi { text-decoration: none; color: inherit; }
.kpi-value.bad { color: var(--danger); }
.checks { list-style: none; margin: 0; padding: 0; display: grid; gap: .1rem; }
.checks li { display: grid; grid-template-columns: 9.5rem minmax(0, 1fr) auto; gap: .75rem; align-items: start; padding: .6rem 0; border-bottom: 1px solid var(--line); }
.checks li:last-child { border-bottom: 0; }
.checks .pill { justify-self: start; }
.sub { color: var(--muted); font-size: .88rem; margin: .1rem 0 0; overflow-wrap: anywhere; }
.mono { font-family: ui-monospace, Consolas, monospace; font-size: .82rem; }
.passed { margin-top: .75rem; }
.passed summary { cursor: pointer; color: var(--muted); font-weight: 700; }
.repairs { list-style: none; margin: 0; padding: 0; }
.repairs li { display: flex; justify-content: space-between; gap: 1rem; align-items: center; padding: .7rem 0; border-bottom: 1px solid var(--line); }
.unavailable { margin-top: 1rem; padding: .8rem 1rem; border-radius: 12px; background: var(--leaf-soft); }
.ask { display: grid; gap: .6rem; margin: .85rem 0; }
.field { display: grid; gap: .25rem; font-weight: 600; font-size: .9rem; flex: 1 1 10rem; }
.row { display: flex; gap: .6rem; align-items: flex-end; flex-wrap: wrap; }
.preview { background: var(--leaf-soft); border-radius: 12px; padding: .75rem 1rem; }
.preview ul { margin: .4rem 0 0; padding-left: 1.1rem; font-size: .88rem; }
.control { display: flex; justify-content: space-between; gap: 1rem; align-items: center; margin-bottom: .75rem; }
.control.changed { border: 1.5px solid var(--danger); }
.rowlink { display: flex; justify-content: space-between; gap: .75rem; width: 100%; text-decoration: none; color: inherit; }
li.sel { background: var(--leaf-soft); border-radius: 10px; }
.right-col { display: grid; justify-items: end; gap: .25rem; }
.case { display: grid; gap: .6rem; }
.case textarea { min-height: 3.2rem; }
.timeline { list-style: none; padding: 0; margin: .5rem 0 0; display: grid; gap: .6rem; }
.timeline li { border-left: 3px solid var(--leaf); padding-left: .75rem; }
.timeline p { margin: .15rem 0 0; }
.filters { margin-bottom: .8rem; }
.note { margin-top: .8rem; }
.nowrap { white-space: nowrap; }
.table-wrap { overflow-x: auto; }
@media (max-width: 640px) {
  .checks li { grid-template-columns: 1fr; gap: .3rem; }
  .repairs li, .control { flex-direction: column; align-items: flex-start; }
}
.email-checks { display: flex; flex-wrap: wrap; gap: .5rem; margin-bottom: .75rem; }
.email-facts { list-style: none; margin: 0 0 .5rem; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: .5rem; }
.email-facts li { display: flex; justify-content: space-between; gap: .5rem; padding: .55rem .7rem; border: 1px solid var(--line, #e3dccd); border-radius: 10px; font-size: .9rem; }
.email-facts li.wide { grid-column: 1 / -1; }
.email-facts b.ok { color: var(--green, #1f7a3a); }
.email-facts b.bad { color: var(--danger, #b42318); }
.pill.warn { background: #fff4e5; color: #8a4b00; }
</style>
