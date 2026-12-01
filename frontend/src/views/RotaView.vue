<!--
  The rota: who works when, a week at a time.

  Managers plan it; everyone else sees their own shifts. Once a shift has
  started, it shows whether the person clocked in on time, late (by how
  much), or not at all, straight from the clocking records. A late mark is
  what the clock says, not a judgement: the reason is the manager's to add.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import { ApiError, api } from '../services/api'
import { session } from '../stores/session'

interface Shift {
  id: string; employee_id: string; employee_name: string; day: string; starts: string; ends: string
  station: string; note: string; state: string; clocked_in: string | null; minutes_late: number | null
}
interface Employee { id: string; name: string; job_title: string; is_active: boolean }

const canPlan = computed(() => session.can('attendance.manage'))
const shifts = ref<Shift[]>([])
const employees = ref<Employee[]>([])
const error = ref('')
const note = ref('')
const busy = ref(false)

function iso(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function mondayOf(d: Date) {
  const m = new Date(d)
  m.setDate(m.getDate() - ((m.getDay() + 6) % 7))
  return m
}
const monday = ref(mondayOf(new Date()))
const days = computed(() => Array.from({ length: 7 }, (_, i) => {
  const d = new Date(monday.value)
  d.setDate(d.getDate() + i)
  return d
}))
const todayIso = iso(new Date())
const weekLabel = computed(() => {
  const end = days.value[6]
  const f = (d: Date) => d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
  return `${f(monday.value)} to ${f(end)}`
})
const byDay = computed(() => {
  const out: Record<string, Shift[]> = {}
  for (const d of days.value) out[iso(d)] = []
  for (const s of shifts.value) (out[s.day] ??= []).push(s)
  return out
})
const hoursPlanned = computed(() => {
  const per: Record<string, number> = {}
  for (const s of shifts.value) {
    const [sh, sm] = s.starts.split(':').map(Number)
    const [eh, em] = s.ends.split(':').map(Number)
    let mins = eh * 60 + em - (sh * 60 + sm)
    if (mins <= 0) mins += 24 * 60
    per[s.employee_name] = (per[s.employee_name] ?? 0) + mins / 60
  }
  return Object.entries(per).sort((a, b) => b[1] - a[1])
})

const STATE: Record<string, string> = {
  upcoming: '', on_time: 'On time', in_now: 'In now', late: 'Late', not_in: 'Did not clock in', on_leave: 'On leave',
}

async function load() {
  error.value = ''
  try {
    shifts.value = await api.get<Shift[]>(`/rota?start=${iso(monday.value)}`)
    if (canPlan.value && !employees.value.length) {
      employees.value = (await api.get<Employee[]>('/people/employees')).filter((e) => e.is_active)
      if (!form.employee_id && employees.value.length) form.employee_id = employees.value[0].id
    }
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the rota.'
  }
}

function move(weeks: number) {
  const m = new Date(monday.value)
  m.setDate(m.getDate() + weeks * 7)
  monday.value = m
  note.value = ''
  load()
}

const form = reactive({ employee_id: '', day: todayIso, starts: '08:00', ends: '16:00', station: '' })

async function add() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/rota', { ...form })
    note.value = 'Shift added. The person sees it on their rota and gets a notice.'
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not add the shift.'
  } finally {
    busy.value = false
  }
}

async function remove(s: Shift) {
  error.value = ''
  try {
    await api.del(`/rota/${s.id}`)
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not remove the shift.'
  }
}

async function copyLastWeek() {
  busy.value = true
  error.value = ''
  const last = new Date(monday.value)
  last.setDate(last.getDate() - 7)
  try {
    const r = await api.post<{ added: number; skipped: number }>('/rota/copy-week', { from_week: iso(last), to_week: iso(monday.value) })
    note.value = `${r.added} shift${r.added === 1 ? '' : 's'} copied from last week${r.skipped ? `; ${r.skipped} skipped because they clashed or the person has left` : ''}.`
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not copy last week.'
  } finally {
    busy.value = false
  }
}

const started = (s: Shift) => new Date(`${s.day}T${s.starts}:00+02:00`).getTime() <= Date.now()

onMounted(load)
</script>

<template>
  <AppShell>
    <PageHead :title="canPlan ? 'Rota' : 'My rota'" :lead="canPlan ? 'Plan the week, and see who came in when.' : 'Your shifts for the week.'">
      <button class="btn-quiet btn-small" @click="move(-1)">Previous week</button>
      <button class="btn-quiet btn-small" @click="monday = mondayOf(new Date()); load()">This week</button>
      <button class="btn-quiet btn-small" @click="move(1)">Next week</button>
    </PageHead>

    <p class="week"><b>{{ weekLabel }}</b></p>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <section v-if="canPlan" class="card add">
      <div class="form">
        <label class="field grow">
          Who
          <select v-model="form.employee_id">
            <option v-for="e in employees" :key="e.id" :value="e.id">{{ e.name }}{{ e.job_title ? ` (${e.job_title})` : '' }}</option>
          </select>
        </label>
        <label class="field">Day<input v-model="form.day" type="date" :min="todayIso" /></label>
        <label class="field">Starts<input v-model="form.starts" type="time" /></label>
        <label class="field">Ends<input v-model="form.ends" type="time" /></label>
        <label class="field">Where<input v-model="form.station" type="text" maxlength="40" placeholder="Till, kitchen" /></label>
        <button class="btn-primary" :disabled="busy || !form.employee_id" @click="add">Add shift</button>
      </div>
      <p class="muted small">
        <template v-if="!employees.length">No staff records yet. They are added under Staff clocking, linked to each person's sign-in.</template>
        <button class="link" :disabled="busy" @click="copyLastWeek">Copy last week into this week</button>
      </p>
    </section>

    <div class="days">
      <section v-for="d in days" :key="iso(d)" class="card day" :class="{ today: iso(d) === todayIso }">
        <h3>{{ d.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'short' }) }}</h3>
        <div v-if="!byDay[iso(d)].length" class="muted small">Nobody on</div>
        <ul>
          <li v-for="s in byDay[iso(d)]" :key="s.id">
            <div class="what">
              <b>{{ s.starts }}–{{ s.ends }}</b> {{ s.employee_name }}
              <span v-if="s.station" class="muted">· {{ s.station }}</span>
            </div>
            <span v-if="STATE[s.state]" class="pill"
                  :class="{ warn: s.state === 'late', danger: s.state === 'not_in', neutral: s.state === 'on_leave' }">
              {{ STATE[s.state] }}<template v-if="s.state === 'late'"> {{ s.minutes_late }} min</template>
            </span>
            <button v-if="canPlan && !started(s)" class="btn-quiet btn-small" @click="remove(s)">Remove</button>
          </li>
        </ul>
      </section>
    </div>

    <section v-if="canPlan && hoursPlanned.length" class="card">
      <h3>Hours planned this week</h3>
      <ul class="hours">
        <li v-for="[name, h] in hoursPlanned" :key="name"><span>{{ name }}</span><b>{{ h.toFixed(1) }} h</b></li>
      </ul>
    </section>
  </AppShell>
</template>

<style scoped>
.week { margin: 0 0 1rem; }
.add { margin-bottom: 1.1rem; }
.form { display: flex; gap: .8rem; flex-wrap: wrap; align-items: flex-end; }
.form .field { flex: 0 1 140px; }
.form .grow { flex: 1 1 220px; }
.small { font-size: .85rem; }
.link { background: none; border: 0; padding: 0; color: var(--green-deep); font-weight: 700; text-decoration: underline; cursor: pointer; }
.days { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: .8rem; margin-bottom: 1.1rem; }
.day h3 { margin: 0 0 .6rem; font-size: 1rem; }
.day.today { border-color: var(--green); box-shadow: 0 0 0 2px var(--leaf-soft); }
.day ul { list-style: none; margin: 0; padding: 0; display: grid; gap: .5rem; }
.day li { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; justify-content: space-between; border-top: 1px solid var(--line); padding-top: .5rem; }
.day li:first-child { border-top: 0; padding-top: 0; }
.what { min-width: 0; overflow-wrap: anywhere; flex: 1 1 140px; }
.hours { list-style: none; margin: 0; padding: 0; display: grid; gap: .3rem; max-width: 420px; }
.hours li { display: flex; justify-content: space-between; }
</style>
