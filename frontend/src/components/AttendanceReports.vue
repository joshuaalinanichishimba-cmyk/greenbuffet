<!--
  Attendance reports, rules and offline clockings to check (1.45.0), for the
  owner and managers on Staff → Clocking. Genuine clocking only.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { api, ApiError, authHeaders } from '../services/api'
import { session } from '../stores/session'

interface PersonRow {
  employee_id: string; name: string; staff_no: string; department: string; days: number; worked_minutes: number
  break_minutes: number; late: number; early: number; long_breaks: number; incomplete: number
  overtime_minutes: number; unpaid_leave_days: number; corrections: number
}
interface DayRow {
  day: string; employee_id: string; name: string; staff_no: string; department: string; in: string; out: string
  worked_minutes: number; break_minutes: number; rota: string; late: boolean; early: boolean; long_break: boolean
  incomplete: boolean; corrected: boolean
}
interface Report { start: string; end: string; people: PersonRow[]; days: DayRow[] }
interface Rules { late_minutes: number; early_minutes: number; break_minutes: number; default_shift: string }
interface OfflineEvent { id: string; kind: string; at: string; status: string; note: string; name: string }

const props = defineProps<{ departments: string[]; employees: { id: string; name: string }[] }>()
const f = reactive({ period: 'month', start: '', end: '', department: '', employee_id: '', view: 'people' as 'people' | 'days' })
const report = ref<Report | null>(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const rules = ref<Rules | null>(null)
const ruleForm = reactive({ late_minutes: 10, early_minutes: 10, break_minutes: 60, default_shift: '' })
const offline = ref<OfflineEvent[]>([])
const mayRules = computed(() => session.can('hr.manage'))
const mayCheck = computed(() => session.canAny('attendance.manage', 'hr.manage'))

const hm = (m: number) => `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`
const at = (iso: string) => new Date(iso).toLocaleString('en-GB', { timeZone: 'Africa/Lusaka', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

function query(extra: Record<string, string> = {}) {
  const q = new URLSearchParams({ period: f.period, view: f.view, ...extra })
  if (f.period === 'custom' && f.start && f.end) { q.set('start', f.start); q.set('end', f.end) }
  if (f.department) q.set('department', f.department)
  if (f.employee_id) q.set('employee_id', f.employee_id)
  return q.toString()
}

async function load() {
  if (f.period === 'custom' && (!f.start || !f.end)) return
  error.value = ''
  try {
    report.value = await api.get<Report>(`/people/attendance/report?${query()}`)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the report.'
  }
}

async function download(fmt: 'csv' | 'xlsx' | 'pdf') {
  busy.value = true
  try {
    const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
    const r = await fetch(`${base}/people/attendance/report?${query({ fmt })}`, { headers: authHeaders() })
    if (!r.ok) throw new Error('The file could not be made.')
    const url = URL.createObjectURL(await r.blob())
    const a = document.createElement('a')
    a.href = url
    a.download = `attendance-${report.value?.start ?? ''}-to-${report.value?.end ?? ''}.${fmt}`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Download failed.'
  } finally {
    busy.value = false
  }
}

async function loadRules() {
  try {
    rules.value = await api.get<Rules>('/people/attendance/rules')
    Object.assign(ruleForm, rules.value)
  } catch { /* shown as defaults */ }
}
async function saveRules() {
  busy.value = true
  error.value = ''
  try {
    rules.value = await api.put<Rules>('/people/attendance/rules', { ...ruleForm, default_shift: ruleForm.default_shift.trim() })
    notice.value = 'Attendance rules saved.'
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save the rules.'
  } finally {
    busy.value = false
  }
}

async function loadOffline() {
  if (!mayCheck.value) return
  try { offline.value = await api.get<OfflineEvent[]>('/people/offline-clock?state=review') } catch { offline.value = [] }
}
async function markChecked(ev: OfflineEvent) {
  await api.post(`/people/offline-clock/${ev.id}/checked`, {})
  await loadOffline()
}

const printIt = () => window.print()
watch(() => ({ ...f }), load, { deep: true })
onMounted(() => { load(); loadRules(); loadOffline() })
</script>

<template>
  <section class="panel att-reports">
    <h3>Attendance reports</h3>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>
    <div class="filters">
      <select v-model="f.period" aria-label="Period">
        <option value="today">Today</option><option value="week">This week</option>
        <option value="month">This month</option><option value="last_month">Last month</option>
        <option value="custom">Choose dates</option>
      </select>
      <template v-if="f.period === 'custom'">
        <input v-model="f.start" type="date" aria-label="From" /><input v-model="f.end" type="date" aria-label="To" />
      </template>
      <select v-model="f.department" aria-label="Department">
        <option value="">All departments</option>
        <option v-for="d in props.departments" :key="d" :value="d">{{ d }}</option>
      </select>
      <select v-model="f.employee_id" aria-label="Employee">
        <option value="">Everyone</option>
        <option v-for="e in props.employees" :key="e.id" :value="e.id">{{ e.name }}</option>
      </select>
      <select v-model="f.view" aria-label="Show">
        <option value="people">Totals per person</option><option value="days">Day by day</option>
      </select>
    </div>
    <div class="exports">
      <button class="btn-quiet btn-small" :disabled="busy || !report" @click="download('pdf')">PDF</button>
      <button class="btn-quiet btn-small" :disabled="busy || !report" @click="download('xlsx')">Excel</button>
      <button class="btn-quiet btn-small" :disabled="busy || !report" @click="download('csv')">CSV</button>
      <button class="btn-quiet btn-small" :disabled="!report" @click="printIt">Print</button>
    </div>
    <template v-if="report">
      <p class="muted small">{{ report.start }} to {{ report.end }}, Lusaka time. Worked time is clock-in to clock-out less breaks.</p>
      <div class="table-wrap">
        <table v-if="f.view === 'people'">
          <thead><tr><th>Name</th><th>Days</th><th>Worked</th><th>Breaks</th><th>Late</th><th>Left early</th>
            <th>Long breaks</th><th>Incomplete</th><th>Approved overtime</th><th>Unpaid leave</th><th>Corrections</th></tr></thead>
          <tbody>
            <tr v-if="!report.people.length"><td colspan="11" class="muted">No clocking in this period.</td></tr>
            <tr v-for="p in report.people" :key="p.employee_id">
              <td><b>{{ p.name }}</b><small class="muted"> {{ p.staff_no }}<template v-if="p.department"> · {{ p.department }}</template></small></td>
              <td class="num">{{ p.days }}</td><td class="num">{{ hm(p.worked_minutes) }}</td><td class="num">{{ hm(p.break_minutes) }}</td>
              <td class="num">{{ p.late }}</td><td class="num">{{ p.early }}</td><td class="num">{{ p.long_breaks }}</td>
              <td class="num">{{ p.incomplete }}</td><td class="num">{{ hm(p.overtime_minutes) }}</td>
              <td class="num">{{ p.unpaid_leave_days }}</td><td class="num">{{ p.corrections }}</td>
            </tr>
          </tbody>
        </table>
        <table v-else>
          <thead><tr><th>Day</th><th>Name</th><th>Rota</th><th>In</th><th>Out</th><th>Worked</th><th>Breaks</th><th>Flags</th></tr></thead>
          <tbody>
            <tr v-if="!report.days.length"><td colspan="8" class="muted">No clocking in this period.</td></tr>
            <tr v-for="d in report.days" :key="d.day + d.employee_id">
              <td class="num">{{ d.day }}</td><td>{{ d.name }}</td><td>{{ d.rota || '—' }}</td>
              <td class="num">{{ d.in }}</td><td class="num">{{ d.out || '—' }}</td>
              <td class="num">{{ hm(d.worked_minutes) }}</td><td class="num">{{ hm(d.break_minutes) }}</td>
              <td class="small">{{ [d.late && 'late', d.early && 'left early', d.long_break && 'long break', d.incomplete && 'no clock-out', d.corrected && 'corrected'].filter(Boolean).join(', ') }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>

  <section v-if="mayCheck && offline.length" class="panel">
    <h3>Offline clockings to check ({{ offline.length }})</h3>
    <p class="muted small">Made on a till during an outage but not applied, for the reason given. Attendance was left as it was: put it right with a correction under Hours if needed, then mark it checked.</p>
    <ul class="plain">
      <li v-for="ev in offline" :key="ev.id">
        <span><b>{{ ev.name }}</b> clock-{{ ev.kind }} at {{ at(ev.at) }} · {{ ev.note }}</span>
        <button class="btn-quiet btn-small" @click="markChecked(ev)">Checked</button>
      </li>
    </ul>
  </section>

  <details v-if="rules" class="panel">
    <summary><b>Attendance rules</b> <span class="muted small">late after {{ rules.late_minutes }} min · early more than {{ rules.early_minutes }} min · breaks over {{ rules.break_minutes }} min flagged{{ rules.default_shift ? ' · usual hours ' + rules.default_shift : '' }}</span></summary>
    <div class="rules">
      <label class="field">Late after (minutes past the rota start)<input v-model.number="ruleForm.late_minutes" type="number" min="0" max="180" :disabled="!mayRules" /></label>
      <label class="field">Left early (minutes before the rota end)<input v-model.number="ruleForm.early_minutes" type="number" min="0" max="180" :disabled="!mayRules" /></label>
      <label class="field">Flag breaks longer than (minutes a day)<input v-model.number="ruleForm.break_minutes" type="number" min="0" max="240" :disabled="!mayRules" /></label>
      <label class="field">Usual hours for days with no rota<input v-model="ruleForm.default_shift" type="text" placeholder="e.g. 08:00-16:00, or empty" :disabled="!mayRules" /></label>
    </div>
    <p class="muted small">These only mark days in reports and on the board. Pay is never reduced by them: overtime is paid only when claimed and approved, and unpaid leave only when approved.</p>
    <button v-if="mayRules" class="btn-primary btn-small" :disabled="busy" @click="saveRules">Save rules</button>
  </details>
</template>

<style scoped>
.att-reports { display: grid; gap: .5rem; }
.filters, .exports { display: flex; flex-wrap: wrap; gap: .4rem; }
.filters select, .filters input { min-height: 40px; }
.rules { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: .6rem; margin: .6rem 0; }
.plain { list-style: none; padding: 0; margin: 0; }
.plain li { display: flex; justify-content: space-between; gap: .5rem; flex-wrap: wrap; padding: .4rem 0; border-top: 1px solid var(--line); }
@media print {
  .filters, .exports, details { display: none; }
}
</style>
