<!--
  Business analytics.

  Simple version: one place to see how the restaurant is doing, from the
  headline figures down to the records behind each one. Choose a period and
  what to compare it with; every section, chart and table follows. Sections
  someone may not see are not offered, and the server refuses them anyway.
  Each person can pin, hide and reorder sections, hide figures they do not
  use, and save filters and report choices; that never changes what they are
  allowed to see.

  Technical version: GET /analytics/meta tells the screen which sections are
  allowed; each section is GET /analytics/sections/{key} with the filters.
  The layout is GET/PUT/DELETE /analytics/layout. Targets, alert rules and
  thresholds are changed only by people holding analytics.targets.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import DataTable from '../components/analytics/DataTable.vue'
import DrillPanel from '../components/analytics/DrillPanel.vue'
import KpiCard, { type Kpi } from '../components/analytics/KpiCard.vue'
import VizChart, { type Chart } from '../components/analytics/VizChart.vue'
import { day, fmt, lusakaToday } from '../components/analytics/format'
import { ApiError, api, getToken } from '../services/api'
import { toNgwee } from '../services/money'

interface Meta {
  sections: { key: string; label: string; allowed: boolean }[]
  periods: { key: string; label: string }[]; comparisons: { key: string; label: string }[]
  reports: { key: string; label: string; default_period: string; allowed: boolean }[]
  settings: { key: string; label: string; value: number; default: number }[]
  can_export: boolean; can_set: boolean
}
interface Layout {
  sections?: string[]; hidden?: string[]; period?: string; compare?: string; kpis_hidden?: Record<string, string[]>
  filters?: { name: string; period: string; start?: string; end?: string; compare: string }[]
  reports?: { name: string; report: string; period: string; compare: string; fmt: string }[]
}
interface Section {
  section: string; title: string; period: { start: string; end: string; label: string; days: number }
  compare: { start: string; end: string; label: string } | null; generated_at: string
  warnings: { level: string; text: string; link: string }[]; kpis?: Kpi[]; charts?: Record<string, Chart | null>
  tables?: Record<string, { title: string; columns: { key: string; label: string; unit: string }[]; rows: Record<string, unknown>[]; note?: string; drill?: string | null }>
  targets?: Target[]; progress?: Target[]; history?: (Target & { month: string })[]
  changes?: { metric: string; label: string; value: number | null; effective_from: string; reason: string; set_by: string; set_at: string }[]
  catalogue?: { metric: string; label: string; unit: string; basis: string; direction: string }[]; can_set?: boolean
  insights?: Insight[]; explain?: string; method?: string; note?: string; budget?: Target[]
  classes?: Record<string, number>; thresholds?: Record<string, number>
}
interface Target { metric: string; label: string; unit: string; direction: string; target: number; actual: number | null;
  achieved: number | null; remaining: number | null; variance: number | null; on_track: boolean | null }
interface Insight { key: string; severity: string; title: string; what: string; figures: { label: string; value: number | null; unit: string }[];
  comparison: string; why: string; hypotheses: string[]; action: string; link: string }
interface Alert { id: string; label: string; severity: string; title: string; detail: string; link: string; status: string;
  created_at: string; acknowledged_by: string | null }
interface Rule { key: string; label: string; meaning: string; threshold: number | null; default_threshold: number | null;
  severity: string; recipients: string; frequency: string; enabled: boolean }

const route = useRoute()
const router = useRouter()
const meta = ref<Meta | null>(null)
const layout = ref<Layout>({})
const presets = ref<Record<string, Layout>>({})
const data = ref<Section | null>(null)
const loading = ref(false)
const error = ref('')
const note = ref('')
const drill = ref('')
const customising = ref(false)
const alerts = ref<Alert[]>([])
const rules = ref<Rule[]>([])
const filters = reactive({ period: 'this_month', start: '', end: '', compare: 'previous' })
const EXTRA_TABS = [{ key: 'reports', label: 'Reports and exports' }, { key: 'alerts', label: 'Alerts' }]

const current = computed(() => String(route.params.section || ''))
const allowed = computed(() => (meta.value?.sections ?? []).filter((s) => s.allowed))
const tabs = computed(() => {
  const pinned = (layout.value.sections ?? []).filter((k) => allowed.value.some((s) => s.key === k))
  const rest = allowed.value.map((s) => s.key).filter((k) => !pinned.includes(k))
  const hidden = layout.value.hidden ?? []
  return [...pinned, ...rest].filter((k) => !hidden.includes(k) || k === current.value)
    .map((k) => allowed.value.find((s) => s.key === k)!).concat(EXTRA_TABS.map((t) => ({ ...t, allowed: true })))
})
const query = computed(() => {
  const q: Record<string, string> = { period: filters.period, compare: filters.compare }
  if (filters.period === 'custom') { q.start = filters.start; q.end = filters.end }
  return q
})
const hiddenKpis = computed(() => layout.value.kpis_hidden?.[current.value] ?? [])
const shownKpis = computed(() => (data.value?.kpis ?? []).filter((k) => customising.value || !hiddenKpis.value.includes(k.label)))
const charts = computed(() => Object.values(data.value?.charts ?? {}).filter((c): c is Chart => !!c))
const tables = computed(() => Object.values(data.value?.tables ?? {}))
const targetRows = computed(() => data.value?.progress ?? data.value?.targets ?? data.value?.budget ?? [])

async function loadMeta() {
  try {
    const [m, l] = await Promise.all([api.get<Meta>('/analytics/meta'), api.get<{ layout: Layout; presets: Record<string, Layout> }>('/analytics/layout')])
    meta.value = m
    layout.value = l.layout ?? {}
    presets.value = l.presets
    filters.period = layout.value.period ?? 'this_month'
    filters.compare = layout.value.compare ?? 'previous'
    if (!current.value) {
      const first = tabs.value[0]?.key
      if (first) router.replace(`/analytics/${first}`)
    }
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not open business analytics.'
  }
}

async function load() {
  if (!current.value || !meta.value) return
  note.value = ''
  if (current.value === 'reports') { data.value = null; return }
  if (current.value === 'alerts') { await loadAlerts(); data.value = null; return }
  if (filters.period === 'custom' && (!filters.start || !filters.end)) return
  loading.value = true
  error.value = ''
  try {
    data.value = await api.get<Section>(`/analytics/sections/${current.value}?${new URLSearchParams(query.value)}`)
    if (['overview', 'insights'].includes(current.value)) loadAlerts()
  } catch (e) {
    data.value = null
    error.value = e instanceof ApiError ? e.message : 'Could not load this section.'
  } finally {
    loading.value = false
  }
}

async function loadAlerts() {
  try {
    alerts.value = await api.get<Alert[]>('/analytics/alerts')
    if (meta.value?.can_set) rules.value = await api.get<Rule[]>('/analytics/alerts/rules')
  } catch { /* the section itself still shows */ }
}

async function saveLayout(next: Layout, message = 'Saved.') {
  layout.value = next
  try {
    await api.put('/analytics/layout', { layout: next })
    note.value = message
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save your layout.'
  }
}
function move(key: string, by: number) {
  const order = tabs.value.filter((t) => !EXTRA_TABS.some((x) => x.key === t.key)).map((t) => t.key)
  const i = order.indexOf(key)
  const j = i + by
  if (i < 0 || j < 0 || j >= order.length) return
  ;[order[i], order[j]] = [order[j], order[i]]
  saveLayout({ ...layout.value, sections: order }, 'Order saved.')
}
function toggleSection(key: string) {
  const hidden = new Set(layout.value.hidden ?? [])
  if (hidden.has(key)) hidden.delete(key); else hidden.add(key)
  saveLayout({ ...layout.value, hidden: [...hidden] })
}
function toggleKpi(label: string) {
  const all = { ...(layout.value.kpis_hidden ?? {}) }
  const set = new Set(all[current.value] ?? [])
  if (set.has(label)) set.delete(label); else set.add(label)
  all[current.value] = [...set]
  saveLayout({ ...layout.value, kpis_hidden: all })
}
function saveDefaults() {
  saveLayout({ ...layout.value, period: filters.period === 'custom' ? 'this_month' : filters.period, compare: filters.compare },
    'This period and comparison will open by default.')
}
function saveFilter() {
  const label = `${meta.value?.periods.find((p) => p.key === filters.period)?.label}${filters.period === 'custom' ? ` ${filters.start} to ${filters.end}` : ''}, ${meta.value?.comparisons.find((c) => c.key === filters.compare)?.label.toLowerCase()}`
  const list = (layout.value.filters ?? []).filter((f) => f.name !== label)
  saveLayout({ ...layout.value, filters: [...list, { name: label, ...query.value } as never] }, 'Filter saved.')
}
function applyFilter(f: { period: string; start?: string; end?: string; compare: string }) {
  Object.assign(filters, { period: f.period, start: f.start ?? '', end: f.end ?? '', compare: f.compare })
}
function removeFilter(name: string) {
  saveLayout({ ...layout.value, filters: (layout.value.filters ?? []).filter((f) => f.name !== name) })
}
async function restoreDefault() {
  try {
    const l = await api.remove<{ layout: Layout }>('/analytics/layout')
    layout.value = l.layout
    note.value = 'Back to the standard layout for your role.'
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not restore the layout.'
  }
}
function usePreset(name: string) {
  saveLayout({ ...layout.value, sections: presets.value[name].sections, period: presets.value[name].period },
    `Using the ${name} view. Only sections you may see are shown.`)
}

function openDrill(link: string) {
  if (link.startsWith('/')) { router.push(link); return }
  drill.value = link
}

const downloading = ref('')
async function download(path: string, fmtName: string) {
  downloading.value = `${path}-${fmtName}`
  error.value = ''
  try {
    const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
    const q = new URLSearchParams({ ...query.value, fmt: fmtName })
    const response = await fetch(`${base}${path}?${q}`, { headers: { Authorization: `Bearer ${getToken()}` } })
    if (!response.ok) {
      let detail = 'The file could not be made.'
      try { detail = (await response.json()).detail ?? detail } catch { /* not JSON */ }
      throw new ApiError(response.status, detail)
    }
    const blob = await response.blob()
    const name = (response.headers.get('Content-Disposition') ?? '').split('filename="')[1]?.replace('"', '')
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = name || `analytics.${fmtName}`
    a.click()
    URL.revokeObjectURL(url)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not download that.'
  } finally {
    downloading.value = ''
  }
}
function saveReport(report: string, fmtName: string) {
  const r = meta.value?.reports.find((x) => x.key === report)
  const name = `${r?.label} (${meta.value?.periods.find((p) => p.key === filters.period)?.label}, ${fmtName.toUpperCase()})`
  const list = (layout.value.reports ?? []).filter((x) => x.name !== name)
  saveLayout({ ...layout.value, reports: [...list, { name, report, period: filters.period, compare: filters.compare, fmt: fmtName }] },
    'Report choice saved.')
}
async function runSaved(r: { report: string; period: string; compare: string; fmt: string }) {
  Object.assign(filters, { period: r.period, compare: r.compare })
  await download(`/analytics/reports/${r.report}/download`, r.fmt)
}

// --- targets (owners) --------------------------------------------------------
const targetForm = reactive({ metric: '', value: '', effective_from: lusakaToday(), reason: '' })
const chosenTarget = computed(() => data.value?.catalogue?.find((c) => c.metric === targetForm.metric))
async function setTarget() {
  const unit = chosenTarget.value?.unit
  let value: number | null
  if (targetForm.value.trim() === '') value = null
  else if (unit === 'ngwee') value = toNgwee(targetForm.value)
  else if (unit === 'percent') value = Math.round(Number(targetForm.value) * 10)
  else value = Math.round(Number(targetForm.value))
  if (value !== null && (Number.isNaN(value) || value < 0)) { error.value = 'Type a number.'; return }
  try {
    await api.post('/analytics/targets', { metric: targetForm.metric, value, effective_from: targetForm.effective_from, reason: targetForm.reason })
    Object.assign(targetForm, { value: '', reason: '' })
    await load()
    note.value = 'Target saved. The earlier value is kept in the history.'
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save the target.'
  }
}
function targetUnit(t: Target) { return t.unit }
function printPage() { window.print() }

// --- alerts -----------------------------------------------------------------
const resolving = reactive({ id: '', note: '' })
async function alertAction(a: Alert, action: 'acknowledge' | 'resolve') {
  try {
    await api.post(`/analytics/alerts/${a.id}/${action}`, action === 'resolve' ? { note: resolving.note } : undefined)
    Object.assign(resolving, { id: '', note: '' })
    await loadAlerts()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'That did not go through.'
  }
}
async function checkNow() {
  try {
    const out = await api.post<{ raised: { title: string }[] }>('/analytics/alerts/check')
    note.value = out.raised.length ? `${out.raised.length} new alert(s).` : 'Checked: nothing new.'
    await loadAlerts()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not run the checks.'
  }
}
async function saveRule(r: Rule) {
  try {
    await api.put(`/analytics/alerts/rules/${r.key}`, { enabled: r.enabled, threshold: r.threshold, severity: r.severity,
      recipients: r.recipients, frequency: r.frequency })
    note.value = `${r.label}: saved.`
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save the rule.'
  }
}
const thresholds = reactive<Record<string, number>>({})
async function saveThresholds() {
  try {
    await api.put('/analytics/settings', { values: { ...thresholds } })
    await loadMeta()
    await load()
    note.value = 'Thresholds saved.'
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save.'
  }
}
watch(meta, (m) => { for (const s of m?.settings ?? []) thresholds[s.key] = s.value })

const SEV: Record<string, string> = { high: 'High priority', medium: 'Worth attention', low: 'For information' }
const updated = computed(() => data.value ? new Date(data.value.generated_at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '')

watch(() => [current.value, filters.period, filters.compare, filters.start, filters.end], load)
onMounted(async () => { await loadMeta(); await load() })
</script>

<template>
  <AppShell>
    <PageHead title="Business analytics" lead="How the restaurant is doing, what changed, and the records behind every figure." />

    <div class="filters card">
      <label class="field">Period
        <select v-model="filters.period">
          <option v-for="p in meta?.periods" :key="p.key" :value="p.key">{{ p.label }}</option>
        </select>
      </label>
      <template v-if="filters.period === 'custom'">
        <label class="field">From<input v-model="filters.start" type="date" /></label>
        <label class="field">To<input v-model="filters.end" type="date" :min="filters.start" /></label>
      </template>
      <label class="field">Compare with
        <select v-model="filters.compare">
          <option v-for="c in meta?.comparisons" :key="c.key" :value="c.key">{{ c.label }}</option>
        </select>
      </label>
      <div class="filter-actions">
        <button class="btn-quiet btn-small" @click="saveFilter">Save filter</button>
        <button class="btn-quiet btn-small" @click="saveDefaults">Open with this</button>
        <button class="btn-quiet btn-small" :aria-pressed="customising" @click="customising = !customising">{{ customising ? 'Done' : 'Arrange' }}</button>
      </div>
      <div v-if="layout.filters?.length" class="saved">
        <span class="muted small">Saved:</span>
        <span v-for="f in layout.filters" :key="f.name" class="chip">
          <button @click="applyFilter(f)">{{ f.name }}</button>
          <button class="x" :aria-label="`Remove ${f.name}`" @click="removeFilter(f.name)">×</button>
        </span>
      </div>
      <p class="muted small tz">Times are Lusaka time. Money is in kwacha.</p>
    </div>

    <div v-if="customising" class="card arrange">
      <h3>Arrange your analytics</h3>
      <p class="muted small">Only changes what you see first. What you may see is decided by your permissions.</p>
      <div class="presets">
        <span class="muted small">Start from:</span>
        <button v-for="(p, name) in presets" :key="name" class="btn-quiet btn-small" @click="usePreset(String(name))">{{ String(name).charAt(0).toUpperCase() + String(name).slice(1) }}</button>
        <button class="btn-quiet btn-small" @click="restoreDefault">Restore default</button>
      </div>
      <ul class="order">
        <li v-for="t in allowed" :key="t.key">
          <span :class="{ off: layout.hidden?.includes(t.key) }">{{ t.label }}</span>
          <span class="row">
            <button class="btn-quiet btn-small" :aria-label="`Move ${t.label} earlier`" @click="move(t.key, -1)">↑</button>
            <button class="btn-quiet btn-small" :aria-label="`Move ${t.label} later`" @click="move(t.key, 1)">↓</button>
            <button class="btn-quiet btn-small" @click="toggleSection(t.key)">{{ layout.hidden?.includes(t.key) ? 'Show' : 'Hide' }}</button>
          </span>
        </li>
      </ul>
    </div>

    <nav class="section-tabs" aria-label="Analytics sections">
      <RouterLink v-for="t in tabs" :key="t.key" :to="`/analytics/${t.key}`" :class="{ active: t.key === current }">{{ t.label }}</RouterLink>
    </nav>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <!-- Reports and exports -->
    <section v-if="current === 'reports'" class="stack">
      <div class="card">
        <h3>Reports</h3>
        <p class="muted small">Each report uses the period chosen above (or its usual period if you leave it as This month). Files say the
          period, when they were made, the currency and any gaps in the data, and hold only what you may see.</p>
        <ul class="reports">
          <li v-for="r in meta?.reports" :key="r.key">
            <span>{{ r.label }}<span v-if="!r.allowed" class="muted small"> · needs a permission you do not have</span></span>
            <span v-if="r.allowed && meta?.can_export" class="row">
              <button v-for="f in ['pdf', 'xlsx', 'csv']" :key="f" class="btn-quiet btn-small" :disabled="!!downloading"
                      @click="download(`/analytics/reports/${r.key}/download`, f)">{{ f === 'xlsx' ? 'Excel' : f.toUpperCase() }}</button>
              <button class="btn-quiet btn-small" @click="saveReport(r.key, 'pdf')">Save</button>
            </span>
          </li>
        </ul>
        <p v-if="!meta?.can_export" class="muted">Downloading needs the analytics export permission.</p>
      </div>
      <div v-if="layout.reports?.length" class="card">
        <h3>My saved reports</h3>
        <ul class="reports">
          <li v-for="r in layout.reports" :key="r.name">
            <span>{{ r.name }}</span>
            <span class="row">
              <button class="btn-primary btn-small" :disabled="!!downloading" @click="runSaved(r)">Download</button>
              <button class="btn-quiet btn-small" @click="saveLayout({ ...layout, reports: (layout.reports ?? []).filter((x) => x.name !== r.name) })">Remove</button>
            </span>
          </li>
        </ul>
      </div>
      <p class="muted small">Scheduled email summaries are not available yet: the system has no background scheduler. Reports are
        downloaded when needed.</p>
    </section>

    <!-- Alerts -->
    <section v-else-if="current === 'alerts'" class="stack">
      <div class="card">
        <div class="head">
          <h3>Open alerts</h3>
          <button class="btn-quiet btn-small" @click="checkNow">Check now</button>
        </div>
        <div v-if="!alerts.length" class="empty">No open alerts.</div>
        <ul class="alerts">
          <li v-for="a in alerts" :key="a.id" :class="`sev-${a.severity}`">
            <div>
              <b>{{ a.title }}</b>
              <span class="muted small">{{ a.label }} · {{ day(a.created_at) }}<template v-if="a.acknowledged_by"> · seen by {{ a.acknowledged_by }}</template></span>
              <span class="small">{{ a.detail }}</span>
            </div>
            <div class="row">
              <RouterLink v-if="a.link" :to="a.link" class="btn-quiet btn-small">Look</RouterLink>
              <button v-if="a.status === 'open'" class="btn-quiet btn-small" @click="alertAction(a, 'acknowledge')">Seen</button>
              <button class="btn-quiet btn-small" @click="Object.assign(resolving, { id: a.id, note: '' })">Resolve</button>
            </div>
            <div v-if="resolving.id === a.id" class="resolve">
              <input v-model="resolving.note" type="text" maxlength="400" placeholder="What was done about it" />
              <button class="btn-primary btn-small" :disabled="resolving.note.trim().length < 5" @click="alertAction(a, 'resolve')">Resolve</button>
            </div>
          </li>
        </ul>
      </div>
      <div v-if="meta?.can_set && rules.length" class="card">
        <h3>Alert rules</h3>
        <p class="muted small">Each alert is raised once for its day, week or month and goes to everyone holding the permission named.
          Checks run when analytics is opened (at most every 30 minutes) or when you press Check now.</p>
        <div class="table-wrap">
          <table class="rules">
            <thead><tr><th>Rule</th><th>On</th><th>Threshold</th><th>Severity</th><th>How often</th><th>Who is told</th><th /></tr></thead>
            <tbody>
              <tr v-for="r in rules" :key="r.key">
                <td>{{ r.label }}<br /><span class="muted small">{{ r.meaning }}</span></td>
                <td><input v-model="r.enabled" type="checkbox" :aria-label="`${r.label} on`" /></td>
                <td><input v-model.number="r.threshold" type="number" min="0" :disabled="r.default_threshold === null" class="num-in" /></td>
                <td><select v-model="r.severity"><option>info</option><option>warning</option><option>critical</option></select></td>
                <td><select v-model="r.frequency"><option>daily</option><option>weekly</option><option>monthly</option></select></td>
                <td><input v-model="r.recipients" type="text" class="perm-in" /></td>
                <td><button class="btn-quiet btn-small" @click="saveRule(r)">Save</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <div v-if="meta?.can_set" class="card">
        <h3>Thresholds</h3>
        <p class="muted small">Ways of looking at the figures. Changing them never changes a recorded figure.</p>
        <div class="limits">
          <label v-for="s in meta.settings" :key="s.key" class="field">{{ s.label }}
            <input v-model.number="thresholds[s.key]" type="number" min="0" />
            <small class="muted">Standard: {{ s.default }}</small>
          </label>
        </div>
        <button class="btn-primary" @click="saveThresholds">Save thresholds</button>
      </div>
    </section>

    <!-- A section -->
    <section v-else-if="data" class="stack" :aria-busy="loading">
      <div class="when">
        <span><b>{{ data.title }}</b> · <template v-if="filters.period !== 'custom'">{{ data.period.label }}: </template>{{ day(data.period.start) }}<template v-if="data.period.days > 1"> to {{ day(data.period.end) }}</template></span>
        <span v-if="data.compare" class="muted">compared with {{ data.compare.label.toLowerCase() }} ({{ day(data.compare.start) }}<template v-if="data.compare.start !== data.compare.end"> to {{ day(data.compare.end) }}</template>)</span>
        <span class="muted">Updated {{ updated }}</span>
        <span v-if="meta?.can_export" class="row">
          <button v-for="f in ['pdf', 'xlsx', 'csv']" :key="f" class="btn-quiet btn-small" :disabled="!!downloading"
                  @click="download(`/analytics/sections/${current}/download`, f)">{{ f === 'xlsx' ? 'Excel' : f.toUpperCase() }}</button>
          <button class="btn-quiet btn-small" @click="printPage">Print</button>
        </span>
      </div>

      <ul v-if="data.warnings.length" class="warnings">
        <li v-for="w in data.warnings" :key="w.text" :class="`w-${w.level}`">
          <span class="icon" aria-hidden="true">{{ w.level === 'critical' ? '⛔' : w.level === 'warning' ? '⚠' : 'ℹ' }}</span>
          <span><span class="sr-only">{{ w.level }}: </span>{{ w.text }}<RouterLink v-if="w.link" :to="w.link"> Open</RouterLink></span>
        </li>
      </ul>

      <p v-if="data.explain" class="explain">{{ data.explain }}</p>
      <p v-if="data.method" class="explain"><b>Method.</b> {{ data.method }}</p>

      <div v-if="shownKpis.length" class="kpis">
        <div v-for="k in shownKpis" :key="k.label + k.key" class="kpi-slot" :class="{ dim: customising && hiddenKpis.includes(k.label) }">
          <KpiCard :kpi="k" :compare-label="data.compare?.label" @drill="openDrill" />
          <button v-if="customising" class="btn-quiet btn-small hide-kpi" @click="toggleKpi(k.label)">{{ hiddenKpis.includes(k.label) ? 'Show' : 'Hide' }}</button>
        </div>
      </div>

      <div v-if="targetRows.length" class="card">
        <h3>Against targets</h3>
        <ul class="targets">
          <li v-for="t in targetRows" :key="t.metric">
            <div class="t-head">
              <span>{{ t.label }}</span>
              <span :class="t.on_track ? 'good' : t.on_track === false ? 'bad' : ''">
                {{ t.on_track ? '✓ On track' : t.on_track === false ? '✗ Off track' : '' }}
              </span>
            </div>
            <div class="bar" role="progressbar" :aria-valuenow="t.achieved ?? 0" aria-valuemin="0" aria-valuemax="100" :aria-label="t.label">
              <span :style="{ width: `${Math.min(t.achieved ?? 0, 100)}%` }" :class="t.on_track ? 'ok' : 'off'" />
            </div>
            <span class="muted small">Actual {{ fmt(t.actual, targetUnit(t)) }} against {{ t.direction === 'at_most' ? 'at most' : 'at least' }}
              {{ fmt(t.target, targetUnit(t)) }}<template v-if="t.achieved !== null"> · {{ t.achieved }}%</template>
              <template v-if="t.remaining"> · {{ t.direction === 'at_most' ? 'over by' : 'still to go' }} {{ fmt(t.remaining, targetUnit(t)) }}</template></span>
          </li>
        </ul>
      </div>

      <!-- Insights -->
      <template v-if="data.insights">
        <p class="explain">{{ data.note }}</p>
        <div v-if="!data.insights.length" class="card empty">Nothing stands out for this period compared with the one before.</div>
        <article v-for="i in data.insights" :key="i.key" class="card insight" :class="`sev-${i.severity}`">
          <header>
            <h3>{{ i.title }}</h3>
            <span class="sev-pill" :class="`p-${i.severity}`">{{ i.severity === 'high' ? '⬤ ' : i.severity === 'medium' ? '◐ ' : '○ ' }}{{ SEV[i.severity] }}</span>
          </header>
          <p>{{ i.what }}</p>
          <dl class="figs">
            <template v-for="f in i.figures" :key="f.label"><dt>{{ f.label }}</dt><dd>{{ fmt(f.value, f.unit) }}</dd></template>
          </dl>
          <p class="small muted">Compared: {{ i.comparison }}</p>
          <p><b>Why it matters.</b> {{ i.why }}</p>
          <p><b>Possible reasons</b> <span class="muted small">(not conclusions)</span></p>
          <ul><li v-for="h in i.hypotheses" :key="h">{{ h }}</li></ul>
          <p><b>Worth considering.</b> {{ i.action }}</p>
          <RouterLink :to="i.link" class="btn-quiet btn-small">See the figures</RouterLink>
        </article>
      </template>

      <!-- Targets section: set and history -->
      <template v-if="data.section === 'targets'">
        <div v-if="data.can_set" class="card">
          <h3>Set a target</h3>
          <p class="muted small">A target starts today or later and never changes a past period. The old value stays in the history.</p>
          <div class="limits">
            <label class="field">Target
              <select v-model="targetForm.metric">
                <option value="" disabled>Choose</option>
                <option v-for="c in data.catalogue" :key="c.metric" :value="c.metric">{{ c.label }}</option>
              </select>
            </label>
            <label class="field">{{ chosenTarget?.unit === 'ngwee' ? 'Kwacha' : chosenTarget?.unit === 'percent' ? 'Percent' : chosenTarget?.unit === 'minutes' ? 'Minutes' : 'Value' }}
              <input v-model="targetForm.value" type="text" inputmode="decimal" placeholder="Empty ends the target" />
            </label>
            <label class="field">From<input v-model="targetForm.effective_from" type="date" :min="lusakaToday()" /></label>
            <label class="field wide">Why<input v-model="targetForm.reason" type="text" maxlength="300" /></label>
          </div>
          <button class="btn-primary" :disabled="!targetForm.metric || targetForm.reason.trim().length < 5" @click="setTarget">Save target</button>
        </div>
        <DataTable v-if="data.history?.length" :table="{ title: 'Past months against the target they had', columns: [
          { key: 'month', label: 'Month', unit: 'text' }, { key: 'label', label: 'Target', unit: 'text' },
          { key: 'target_text', label: 'Target value', unit: 'text' }, { key: 'actual_text', label: 'Actual', unit: 'text' },
          { key: 'achieved', label: 'Achieved', unit: 'percent' }, { key: 'met', label: 'Met', unit: 'text' }],
          rows: data.history.map((h) => ({ ...h, target_text: fmt(h.target, h.unit), actual_text: fmt(h.actual, h.unit), met: h.on_track ? 'Yes' : h.on_track === false ? 'No' : '—' })) }" />
        <DataTable :table="{ title: 'Every target change', columns: [
          { key: 'set_at', label: 'Changed', unit: 'date' }, { key: 'label', label: 'Target', unit: 'text' },
          { key: 'value_text', label: 'Value', unit: 'text' }, { key: 'effective_from', label: 'From', unit: 'date' },
          { key: 'set_by', label: 'By', unit: 'text' }, { key: 'reason', label: 'Why', unit: 'text' }],
          rows: (data.changes ?? []).map((c) => ({ ...c, value_text: c.value === null ? 'Ended' : fmt(c.value, data!.catalogue?.find((x) => x.metric === c.metric)?.unit === 'percent' ? 'tenths_percent' : data!.catalogue?.find((x) => x.metric === c.metric)?.unit ?? 'count') })) }" />
      </template>

      <div v-if="charts.length" class="charts">
        <VizChart v-for="c in charts" :key="c.title" :chart="c" @drill="openDrill" />
      </div>
      <div class="tables">
        <DataTable v-for="t in tables" :key="t.title" :table="t" @drill="openDrill" />
      </div>
      <div v-if="['overview', 'insights'].includes(current) && alerts.length" class="card">
        <div class="head"><h3>Open alerts</h3><RouterLink to="/analytics/alerts" class="btn-quiet btn-small">All alerts</RouterLink></div>
        <ul class="alerts">
          <li v-for="a in alerts.slice(0, 5)" :key="a.id" :class="`sev-${a.severity}`"><div><b>{{ a.title }}</b><span class="small">{{ a.detail }}</span></div></li>
        </ul>
      </div>
    </section>
    <div v-else-if="loading" class="card empty">Working out the figures…</div>

    <DrillPanel v-if="drill" :link="drill" :filters="query" @close="drill = ''" />
  </AppShell>
</template>

<style scoped>
.card { margin-bottom: 1rem; }
.card h3 { margin: 0 0 .6rem; }
.stack { display: flex; flex-direction: column; gap: 1rem; }
.stack > .card { margin-bottom: 0; }
.filters { display: flex; flex-wrap: wrap; gap: .7rem 1rem; align-items: flex-end; }
.filter-actions { display: flex; flex-wrap: wrap; gap: .4rem; margin-left: auto; }
.saved { flex-basis: 100%; display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; }
.chip { display: inline-flex; border: 1px solid var(--line); border-radius: 999px; overflow: hidden; }
.chip button { border: 0; background: var(--paper); color: var(--ink); padding: .25rem .6rem; font-size: .8rem; cursor: pointer; min-height: 30px; }
.chip .x { border-left: 1px solid var(--line); color: var(--muted); }
.tz { flex-basis: 100%; margin: 0; }
.section-tabs { display: flex; gap: .3rem; overflow-x: auto; padding-bottom: .4rem; margin-bottom: 1rem; scrollbar-width: thin; }
.section-tabs a { white-space: nowrap; padding: .45rem .8rem; border-radius: 999px; border: 1px solid var(--line); color: var(--ink);
  text-decoration: none; font-size: .88rem; background: var(--paper); }
.section-tabs a.active { background: var(--forest); color: #fff; border-color: var(--forest); font-weight: 700; }
.when { display: flex; flex-wrap: wrap; gap: .3rem 1rem; align-items: center; font-size: .9rem; }
.when .row { margin-left: auto; }
.row { display: flex; gap: .4rem; flex-wrap: wrap; align-items: center; }
.warnings { list-style: none; margin: 0; padding: 0; display: grid; gap: .4rem; }
.warnings li { display: flex; gap: .5rem; padding: .5rem .7rem; border-radius: 10px; font-size: .88rem; background: var(--leaf-soft); color: var(--ink); }
.warnings .w-warning { background: var(--warn-soft); }
.warnings .w-critical { background: var(--danger-soft); }
.explain { margin: 0; font-size: .88rem; color: var(--muted); max-width: 75ch; }
.kpis { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 165px), 1fr)); gap: .8rem; }
.kpi-slot { display: flex; flex-direction: column; gap: .3rem; }
.kpi-slot.dim { opacity: .45; }
.hide-kpi { align-self: flex-start; }
.charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 440px), 1fr)); gap: 1rem; }
.tables { display: grid; gap: 1rem; }
.targets { list-style: none; margin: 0; padding: 0; display: grid; gap: .8rem; }
.t-head { display: flex; justify-content: space-between; gap: .6rem; font-weight: 600; }
.good { color: var(--green-deep); }
.bad { color: var(--danger); }
.bar { height: 10px; border-radius: 999px; background: var(--line); overflow: hidden; margin: .3rem 0; }
.bar span { display: block; height: 100%; border-radius: 999px; }
.bar .ok { background: var(--green); }
.bar .off { background: var(--warn); }
.insight header { display: flex; justify-content: space-between; gap: .6rem; align-items: baseline; flex-wrap: wrap; }
.insight p { margin: .35rem 0; }
.insight ul { margin: .2rem 0 .6rem 1.1rem; padding: 0; }
.insight.sev-high { border-left: 4px solid var(--danger); }
.insight.sev-medium { border-left: 4px solid var(--warn); }
.sev-pill { font-size: .78rem; font-weight: 700; border-radius: 999px; padding: .15rem .6rem; background: var(--leaf-soft); color: var(--ink); }
.sev-pill.p-high { background: var(--danger-soft); color: var(--danger); }
.sev-pill.p-medium { background: var(--warn-soft); color: var(--warn); }
.figs { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: .2rem .8rem; margin: .4rem 0; }
.figs dt { font-size: .78rem; color: var(--muted); }
.figs dd { margin: 0 0 .3rem; font-weight: 700; font-variant-numeric: tabular-nums; }
.reports, .alerts, .order { list-style: none; margin: 0; padding: 0; display: grid; gap: .5rem; }
.reports li, .order li { display: flex; justify-content: space-between; gap: .6rem; flex-wrap: wrap; align-items: center; border-top: 1px solid var(--line); padding-top: .5rem; }
.reports li:first-child, .order li:first-child { border-top: 0; padding-top: 0; }
.order .off { color: var(--muted); text-decoration: line-through; }
.alerts li { display: flex; justify-content: space-between; gap: .6rem; flex-wrap: wrap; padding: .5rem .7rem; border-radius: 10px; background: var(--leaf-soft); }
.alerts li > div:first-child { display: grid; gap: .15rem; min-width: 0; flex: 1 1 260px; }
.alerts .sev-warning { background: var(--warn-soft); }
.alerts .sev-critical { background: var(--danger-soft); }
.resolve { flex-basis: 100%; display: flex; gap: .5rem; flex-wrap: wrap; }
.resolve input { flex: 1 1 220px; }
.head { display: flex; justify-content: space-between; align-items: center; gap: .6rem; }
.limits { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: .7rem; margin-bottom: .8rem; }
.limits .wide { grid-column: 1 / -1; }
.rules td { vertical-align: top; }
.num-in { width: 90px; }
.perm-in { width: 150px; }
.presets { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; margin-bottom: .6rem; }
.small { font-size: .82rem; }
.empty { color: var(--muted); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
@media print {
  .filters, .section-tabs, .arrange, .when .row, .hide-kpi { display: none !important; }
}
</style>
