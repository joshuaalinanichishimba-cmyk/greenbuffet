<!--
  Hours: clocking corrections and overtime.

  Everyone who clocks in can ask here for their own record to be put right
  (a forgotten clock-in or clock-out, the wrong times, the wrong rota shift)
  and can claim overtime for a day they worked past the rota. Managers see
  everyone's requests and decide them, but never their own: someone other
  than the person who asked, and other than the person it is about, decides.
  The time first recorded is always kept beside the corrected one.

  Overtime is paid only once the owners have set the overtime rate and the
  hours in a working month under Settings. Until then claims can still be
  made and approved, and the payroll shows a warning instead of a guess.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import { ApiError, api } from '../services/api'
import { lusakaToday } from '../components/analytics/format'
import { kwacha } from '../services/money'
import { session } from '../stores/session'

interface Correction {
  id: string; employee_id: string; employee_name: string; day: string; kind: string
  proposed_in: string | null; proposed_out: string | null; proposed_starts: string; proposed_ends: string
  original: Record<string, string | null>; reason: string; status: string; requested_by: string
  decided_by: string | null; decided_at: string | null; decision_note: string; after_payroll: boolean; can_decide: boolean
}
interface Overtime {
  id: string; employee_id: string; employee_name: string; day: string; scheduled_minutes: number; worked_minutes: number
  minutes: number; rest_day: boolean; reason: string; status: string; requested_by: string; decided_by: string | null
  decision_note: string; paid_in: string | null; pay_ngwee: number; can_decide: boolean
}
interface Candidate { employee_id: string; employee_name: string; day: string; scheduled_minutes: number; worked_minutes: number; extra_minutes: number }
interface Policy { multiplier: number; sunday: number; hours: number; ready: boolean; minimum_minutes: number }
interface Employee { id: string; name: string }

const manager = computed(() => session.canAny('attendance.manage'))
const corrections = ref<Correction[]>([])
const overtime = ref<Overtime[]>([])
const candidates = ref<Candidate[]>([])
const policy = ref<Policy | null>(null)
const staff = ref<Employee[]>([])
const error = ref('')
const note = ref('')
const busy = ref(false)

const KINDS: Record<string, string> = {
  missing_in: 'Forgot to clock in', missing_out: 'Forgot to clock out', wrong_times: 'Wrong times', wrong_shift: 'Wrong rota shift',
}
const STATUS: Record<string, string> = { waiting: 'Waiting', approved: 'Approved', rejected: 'Turned down' }

const today = lusakaToday()
const ask = reactive({ employee_id: '', day: today, kind: 'missing_out', clock_in: '', clock_out: '', reason: '' })
const claim = reactive({ employee_id: '', day: today, minutes: 0, reason: '' })
const deciding = reactive({ id: '', what: '' as 'correction' | 'overtime' | '', note: '' })

const waitingCorrections = computed(() => corrections.value.filter((c) => c.status === 'waiting'))
const waitingOvertime = computed(() => overtime.value.filter((o) => o.status === 'waiting'))
const decidedCorrections = computed(() => corrections.value.filter((c) => c.status !== 'waiting').slice(0, 40))
const decidedOvertime = computed(() => overtime.value.filter((o) => o.status !== 'waiting').slice(0, 40))

const hm = (minutes: number) => `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`
const clock = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka' }) : '—'
const dayName = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short' })

function proposed(c: Correction) {
  if (c.kind === 'wrong_shift') return `rota ${c.original.starts}–${c.original.ends} → ${c.proposed_starts}–${c.proposed_ends}`
  const was = `${clock(c.original.clock_in)}–${clock(c.original.clock_out)}`
  const now = `${c.proposed_in ? clock(c.proposed_in) : clock(c.original.clock_in)}–${c.proposed_out ? clock(c.proposed_out) : clock(c.original.clock_out)}`
  return c.kind === 'missing_in' ? `add ${now}` : `${was} → ${now}`
}

async function load() {
  error.value = ''
  try {
    const [c, o, cand, p] = await Promise.all([
      api.get<Correction[]>('/hours/corrections'),
      api.get<Overtime[]>('/hours/overtime'),
      api.get<Candidate[]>('/hours/overtime/candidates'),
      api.get<Policy>('/hours/policy'),
    ])
    corrections.value = c
    overtime.value = o
    candidates.value = cand
    policy.value = p
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load hours.'
  }
  if (manager.value && !staff.value.length) {
    // Only people with HR access can list the staff. A manager without it
    // still decides requests and asks for themselves.
    try {
      staff.value = await api.get<Employee[]>('/people/employees')
    } catch {
      staff.value = []
    }
  }
}

async function sendCorrection() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/hours/corrections', {
      employee_id: ask.employee_id || null, day: ask.day, kind: ask.kind,
      clock_in: ask.kind === 'missing_out' ? '' : ask.clock_in, clock_out: ask.clock_out,
      reason: ask.reason,
    })
    Object.assign(ask, { clock_in: '', clock_out: '', reason: '' })
    note.value = 'Sent. A manager other than you will decide it.'
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not send that.'
  } finally {
    busy.value = false
  }
}

function useCandidate(c: Candidate) {
  Object.assign(claim, { employee_id: c.employee_id, day: c.day, minutes: c.extra_minutes, reason: '' })
  document.getElementById('claim')?.scrollIntoView({ behavior: 'smooth' })
}

async function sendClaim() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/hours/overtime', {
      employee_id: claim.employee_id || null, day: claim.day, minutes: Number(claim.minutes), reason: claim.reason,
    })
    Object.assign(claim, { minutes: 0, reason: '' })
    note.value = 'Overtime claimed. A manager other than you will decide it.'
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not claim that.'
  } finally {
    busy.value = false
  }
}

async function decide(what: 'correction' | 'overtime', id: string, verdict: 'approve' | 'reject', text = '') {
  busy.value = true
  error.value = ''
  try {
    const base = what === 'correction' ? '/hours/corrections' : '/hours/overtime'
    const out = await api.post<Correction | Overtime>(`${base}/${id}/${verdict}`, { note: text })
    Object.assign(deciding, { id: '', what: '', note: '' })
    note.value = verdict === 'reject' ? 'Turned down. The person has been told why.'
      : 'after_payroll' in out && out.after_payroll
        ? 'Approved. That month\'s payroll was already final, so it is not changed: settle any difference in the next one.'
        : 'Approved.'
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'That did not go through.'
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <AppShell>
    <PageHead
      title="Hours and overtime"
      :lead="manager
        ? 'Clocking corrections and overtime for the team. You decide other people\'s requests, never your own.'
        : 'Put your clocking right, and claim time worked past the rota.'"
    />
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>
    <p v-if="policy && !policy.ready" class="notice">
      The overtime rate is not set yet, so approved overtime is recorded but not paid. The owners set it under
      Settings, Payroll and overtime.
    </p>

    <section v-if="manager" class="card">
      <h3>To decide</h3>
      <div v-if="!waitingCorrections.length && !waitingOvertime.length" class="empty">Nothing waiting.</div>
      <ul class="rows">
        <li v-for="c in waitingCorrections" :key="c.id">
          <div class="what">
            <span><b>{{ c.employee_name }}</b> · {{ dayName(c.day) }} · {{ KINDS[c.kind] ?? c.kind }}</span>
            <span>{{ proposed(c) }}</span>
            <span class="muted small">“{{ c.reason }}” asked by {{ c.requested_by }}</span>
          </div>
          <div v-if="c.can_decide" class="row">
            <button class="btn-primary btn-small" :disabled="busy" @click="decide('correction', c.id, 'approve')">Approve</button>
            <button class="btn-quiet btn-small" @click="Object.assign(deciding, { id: c.id, what: 'correction', note: '' })">Turn down</button>
          </div>
          <span v-else class="muted small">Someone else decides this one</span>
          <div v-if="deciding.id === c.id" class="decide">
            <label class="field grow">Why<input v-model="deciding.note" type="text" maxlength="300" /></label>
            <button class="btn-primary btn-small" :disabled="busy || deciding.note.trim().length < 5" @click="decide('correction', c.id, 'reject', deciding.note)">Turn down</button>
            <button class="btn-quiet btn-small" @click="deciding.id = ''">Cancel</button>
          </div>
        </li>
        <li v-for="o in waitingOvertime" :key="o.id">
          <div class="what">
            <span><b>{{ o.employee_name }}</b> · {{ dayName(o.day) }} · overtime {{ hm(o.minutes) }}<template v-if="o.rest_day"> (Sunday)</template></span>
            <span class="muted small">Rota {{ hm(o.scheduled_minutes) }}, clocked {{ hm(o.worked_minutes) }} · “{{ o.reason }}” asked by {{ o.requested_by }}</span>
          </div>
          <div v-if="o.can_decide" class="row">
            <button class="btn-primary btn-small" :disabled="busy" @click="decide('overtime', o.id, 'approve')">Approve</button>
            <button class="btn-quiet btn-small" @click="Object.assign(deciding, { id: o.id, what: 'overtime', note: '' })">Turn down</button>
          </div>
          <span v-else class="muted small">Someone else decides this one</span>
          <div v-if="deciding.id === o.id" class="decide">
            <label class="field grow">Why<input v-model="deciding.note" type="text" maxlength="300" /></label>
            <button class="btn-primary btn-small" :disabled="busy || deciding.note.trim().length < 5" @click="decide('overtime', o.id, 'reject', deciding.note)">Turn down</button>
            <button class="btn-quiet btn-small" @click="deciding.id = ''">Cancel</button>
          </div>
        </li>
      </ul>
    </section>

    <div class="two">
      <section class="card">
        <h3>Put a clocking right</h3>
        <div class="form">
          <label v-if="manager && staff.length" class="field">For
            <select v-model="ask.employee_id">
              <option value="">Myself</option>
              <option v-for="e in staff" :key="e.id" :value="e.id">{{ e.name }}</option>
            </select>
          </label>
          <label class="field">Day<input v-model="ask.day" type="date" :max="today" /></label>
          <label class="field">What happened
            <select v-model="ask.kind">
              <option value="missing_out">Forgot to clock out</option>
              <option value="missing_in">Forgot to clock in</option>
              <option value="wrong_times">The times are wrong</option>
            </select>
          </label>
          <label v-if="ask.kind !== 'missing_out'" class="field">Started at<input v-model="ask.clock_in" type="time" /></label>
          <label class="field">Finished at<input v-model="ask.clock_out" type="time" /></label>
          <label class="field wide">Reason<input v-model="ask.reason" type="text" maxlength="300" placeholder="Say what happened" /></label>
        </div>
        <p class="muted small">A wrong rota shift is put right by a manager on the Rota screen.</p>
        <button class="btn-primary" :disabled="busy || ask.reason.trim().length < 5" @click="sendCorrection">Ask for the correction</button>
      </section>

      <section id="claim" class="card">
        <h3>Claim overtime</h3>
        <div v-if="candidates.length" class="cands">
          <span class="muted small">Days past the rota with nothing claimed yet:</span>
          <button v-for="c in candidates.slice(0, 8)" :key="c.employee_id + c.day" class="chip" @click="useCandidate(c)">
            <template v-if="manager">{{ c.employee_name }} · </template>{{ dayName(c.day) }} · +{{ hm(c.extra_minutes) }}
          </button>
        </div>
        <div class="form">
          <label v-if="manager && staff.length" class="field">For
            <select v-model="claim.employee_id">
              <option value="">Myself</option>
              <option v-for="e in staff" :key="e.id" :value="e.id">{{ e.name }}</option>
            </select>
          </label>
          <label class="field">Day<input v-model="claim.day" type="date" :max="today" /></label>
          <label class="field">Minutes<input v-model.number="claim.minutes" type="number" min="1" max="960" /></label>
          <label class="field wide">Reason<input v-model="claim.reason" type="text" maxlength="300" placeholder="Why the extra time was needed" /></label>
        </div>
        <button class="btn-primary" :disabled="busy || !claim.minutes || claim.reason.trim().length < 5" @click="sendClaim">Claim</button>
      </section>
    </div>

    <section class="card">
      <h3>{{ manager ? 'Decided' : 'My requests' }}</h3>
      <div v-if="!decidedCorrections.length && !decidedOvertime.length && (manager || (!waitingCorrections.length && !waitingOvertime.length))" class="empty">Nothing yet.</div>
      <ul class="rows">
        <template v-if="!manager">
          <li v-for="c in waitingCorrections" :key="c.id">
            <div class="what"><span>{{ dayName(c.day) }} · {{ KINDS[c.kind] }} · {{ proposed(c) }}</span></div>
            <span class="pill neutral">Waiting</span>
          </li>
          <li v-for="o in waitingOvertime" :key="o.id">
            <div class="what"><span>{{ dayName(o.day) }} · overtime {{ hm(o.minutes) }}</span></div>
            <span class="pill neutral">Waiting</span>
          </li>
        </template>
        <li v-for="c in decidedCorrections" :key="c.id">
          <div class="what">
            <span><template v-if="manager"><b>{{ c.employee_name }}</b> · </template>{{ dayName(c.day) }} · {{ KINDS[c.kind] ?? c.kind }} · {{ proposed(c) }}</span>
            <span class="muted small">{{ c.decided_by }}<template v-if="c.decision_note"> · “{{ c.decision_note }}”</template><template v-if="c.after_payroll"> · after that month's payroll was final</template></span>
          </div>
          <span class="pill" :class="{ neutral: c.status !== 'approved' }">{{ STATUS[c.status] ?? c.status }}</span>
        </li>
        <li v-for="o in decidedOvertime" :key="o.id">
          <div class="what">
            <span><template v-if="manager"><b>{{ o.employee_name }}</b> · </template>{{ dayName(o.day) }} · overtime {{ hm(o.minutes) }}</span>
            <span class="muted small">
              {{ o.decided_by }}<template v-if="o.decision_note"> · “{{ o.decision_note }}”</template>
              <template v-if="o.paid_in"> · paid in {{ o.paid_in }}: {{ kwacha(o.pay_ngwee) }}</template>
            </span>
          </div>
          <span class="pill" :class="{ neutral: o.status !== 'approved' }">{{ STATUS[o.status] ?? o.status }}</span>
        </li>
      </ul>
    </section>
  </AppShell>
</template>

<style scoped>
.card { margin-bottom: 1.1rem; }
.card h3 { margin: 0 0 .8rem; }
.two { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 1.1rem; }
.form { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: .7rem; margin-bottom: .8rem; }
.form .wide { grid-column: 1 / -1; }
.rows { list-style: none; margin: 0; padding: 0; display: grid; gap: .7rem; }
.rows > li { display: flex; flex-wrap: wrap; gap: .5rem 1rem; align-items: center; justify-content: space-between; border-top: 1px solid var(--line); padding-top: .7rem; }
.rows > li:first-child { border-top: 0; padding-top: 0; }
.what { display: grid; gap: .15rem; min-width: 0; flex: 1 1 280px; overflow-wrap: anywhere; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; }
.decide { flex-basis: 100%; display: flex; gap: .6rem; flex-wrap: wrap; align-items: flex-end; }
.decide .grow { flex: 1 1 240px; }
.cands { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; margin-bottom: .8rem; }
.chip { border: 1px solid var(--line); background: var(--paper); color: var(--ink); border-radius: 999px; padding: .3rem .7rem; font-size: .85rem; cursor: pointer; min-height: 32px; }
.small { font-size: .85rem; }
</style>
