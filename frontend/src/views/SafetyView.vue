<!--
  Food safety: the day's checklists, fridge and freezer temperatures, food
  prepared ahead with its use-by time, and the equipment with its faults.

  Built for the kitchen tablet: big buttons, one thing at a time, and every
  out-of-range reading or skipped item has to say what was done about it.
  The same records print as the temperature log and checklist report an
  inspector asks for (Reports).
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import SubNav from '../components/SubNav.vue'
import { ApiError, api } from '../services/api'
import { session } from '../stores/session'

interface Checklist { id: string; name: string; timing: string; items: string[]; done_by: string | null; done_at: string | null; all_done: boolean | null }
interface Template { id: string; name: string; timing: string; items: string[]; is_active: boolean }
interface Equipment {
  id: string; name: string; kind: string; location: string; serial: string; temp_min: number | null; temp_max: number | null
  service_due: string | null; service_overdue: boolean; state: string; note: string; is_active: boolean; holds_food: boolean
  last_reading: number | null; last_reading_at: string | null; last_in_range: boolean | null; reading_due: boolean; open_faults: number
}
interface Label { id: string; item: string; quantity: string; made_at: string; use_by: string; made_by: string; status: string; state: string }
interface Fault { id: string; equipment_id: string; equipment_name: string; description: string; reported_by: string; at: string; status: string; fixed_by: string | null; fix_note: string }
interface Run { id: string; template_name: string; day: string; results: { item: string; done: boolean; note: string }[]; all_done: boolean; done_by: string; at: string; note: string }
interface Reading { id: string; equipment_name: string; at: string; celsius: number; in_range: boolean; safe_range: string; action: string; recorded_by: string }
interface Today {
  checklists: Checklist[]; equipment: Equipment[]; labels: Label[]
  readings_due: number; out_of_range: number; faults_open: number; labels_expired: number; labels_soon: number
}

const route = useRoute()
const tab = computed(() => (route.params.section as string) || 'today')
const canManage = computed(() => session.can('safety.manage'))

const today = ref<Today | null>(null)
const templates = ref<Template[]>([])
const equipment = ref<Equipment[]>([])
const faults = ref<Fault[]>([])
const runs = ref<Run[]>([])
const readings = ref<Reading[]>([])
const error = ref('')
const note = ref('')
const busy = ref(false)

const KINDS: Record<string, string> = { fridge: 'Fridge', freezer: 'Freezer', hot_holding: 'Hot holding', oven: 'Oven', blender: 'Blender', other: 'Other' }
const TIMES: Record<string, string> = { opening: 'Opening', during: 'During the day', closing: 'Closing', cleaning: 'Cleaning', weekly: 'Weekly' }
const STATES: Record<string, string> = { working: 'Working', fault: 'Fault reported', out_of_service: 'Out of service' }

const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
const range = (e: Equipment) => `${e.temp_min ?? 'any'}°C to ${e.temp_max ?? 'any'}°C`

function fail(e: unknown, fallback: string) {
  error.value = e instanceof ApiError ? e.message : fallback
}

async function load() {
  error.value = ''
  try {
    if (tab.value === 'today') today.value = await api.get<Today>('/safety/today')
    if (tab.value === 'checklists') {
      ;[templates.value, runs.value] = await Promise.all([api.get<Template[]>('/safety/checklists'), api.get<Run[]>('/safety/checklists/runs')])
    }
    if (tab.value === 'equipment') {
      ;[equipment.value, faults.value, readings.value] = await Promise.all([
        api.get<Equipment[]>('/safety/equipment?include_retired=true'),
        api.get<Fault[]>('/safety/faults?status=open'),
        api.get<Reading[]>('/safety/readings'),
      ])
    }
  } catch (e) {
    fail(e, 'Could not load food safety.')
  }
}

// ---- doing a checklist ----
const doing = ref<Checklist | null>(null)
const ticks = ref<{ done: boolean; note: string }[]>([])
const runNote = ref('')

function startChecklist(c: Checklist) {
  doing.value = c
  ticks.value = c.items.map(() => ({ done: false, note: '' }))
  runNote.value = ''
  note.value = ''
}

async function saveChecklist() {
  if (!doing.value) return
  busy.value = true
  error.value = ''
  try {
    await api.post(`/safety/checklists/${doing.value.id}/runs`, { results: ticks.value, note: runNote.value })
    note.value = `${doing.value.name} checklist saved.`
    doing.value = null
    await load()
  } catch (e) {
    fail(e, 'Could not save the checklist.')
  } finally {
    busy.value = false
  }
}

// ---- temperatures ----
const reading = reactive<{ id: string; celsius: string | number; action: string }>({ id: '', celsius: '', action: '' })
const readingOut = computed(() => {
  const e = today.value?.equipment.find((x) => x.id === reading.id) ?? equipment.value.find((x) => x.id === reading.id)
  // A number box hands back a number once something is typed, and an empty
  // string when it is cleared, so both are read through String().
  const raw = String(reading.celsius ?? '').trim()
  const c = Number(raw)
  if (!e || raw === '' || Number.isNaN(c)) return false
  return (e.temp_min !== null && c < e.temp_min) || (e.temp_max !== null && c > e.temp_max)
})

async function saveReading() {
  busy.value = true
  error.value = ''
  try {
    const r = await api.post<Reading>(`/safety/equipment/${reading.id}/readings`, { celsius: Number(reading.celsius), action: reading.action })
    note.value = `${r.equipment_name}: ${r.celsius.toFixed(1)}°C recorded${r.in_range ? '' : ', out of range. A manager has been told.'}`
    Object.assign(reading, { id: '', celsius: '', action: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not record the temperature.')
  } finally {
    busy.value = false
  }
}

// ---- use-by labels ----
const label = reactive({ item: '', quantity: '', hours: '24' })

async function addLabel() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/safety/use-by', { item: label.item, quantity: label.quantity, hours: Number(label.hours) })
    note.value = `${label.item} labelled. Write the use-by time on the container too.`
    Object.assign(label, { item: '', quantity: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not add the label.')
  } finally {
    busy.value = false
  }
}

async function closeLabel(l: Label, outcome: 'used' | 'discarded') {
  error.value = ''
  try {
    await api.post(`/safety/use-by/${l.id}/close`, { outcome })
    await load()
  } catch (e) {
    fail(e, 'Could not close the label.')
  }
}

// ---- faults ----
const faulting = reactive({ id: '', description: '', out_of_service: false })

async function reportFault() {
  busy.value = true
  error.value = ''
  try {
    await api.post(`/safety/equipment/${faulting.id}/faults`, { description: faulting.description, out_of_service: faulting.out_of_service })
    note.value = 'Fault reported. A manager has been told.'
    Object.assign(faulting, { id: '', description: '', out_of_service: false })
    await load()
  } catch (e) {
    fail(e, 'Could not report the fault.')
  } finally {
    busy.value = false
  }
}

const fixing = reactive({ id: '', note: '' })

async function fixFault() {
  busy.value = true
  error.value = ''
  try {
    await api.post(`/safety/faults/${fixing.id}/fix`, { note: fixing.note })
    Object.assign(fixing, { id: '', note: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not close the fault.')
  } finally {
    busy.value = false
  }
}

// ---- managers: equipment and checklist set-up ----
const eqForm = reactive<{
  id: string; name: string; kind: string; location: string; serial: string; temp_min: string | number; temp_max: string | number
  service_due: string; note: string; is_active: boolean
}>({ id: '', name: '', kind: 'fridge', location: '', serial: '', temp_min: '', temp_max: '', service_due: '', note: '', is_active: true })
const eqOpen = ref(false)

function editEquipment(e?: Equipment) {
  Object.assign(eqForm, e
    ? { id: e.id, name: e.name, kind: e.kind, location: e.location, serial: e.serial, temp_min: e.temp_min?.toString() ?? '',
        temp_max: e.temp_max?.toString() ?? '', service_due: e.service_due ?? '', note: e.note, is_active: e.is_active }
    : { id: '', name: '', kind: 'fridge', location: '', serial: '', temp_min: '', temp_max: '', service_due: '', note: '', is_active: true })
  eqOpen.value = true
}

async function saveEquipment() {
  busy.value = true
  error.value = ''
  const body = {
    name: eqForm.name, kind: eqForm.kind, location: eqForm.location, serial: eqForm.serial,
    temp_min: eqForm.temp_min === '' ? null : Number(eqForm.temp_min), temp_max: eqForm.temp_max === '' ? null : Number(eqForm.temp_max),
    service_due: eqForm.service_due || null, note: eqForm.note, is_active: eqForm.is_active,
  }
  try {
    if (eqForm.id) await api.put(`/safety/equipment/${eqForm.id}`, body)
    else await api.post('/safety/equipment', body)
    eqOpen.value = false
    await load()
  } catch (e) {
    fail(e, 'Could not save the equipment.')
  } finally {
    busy.value = false
  }
}

const tplForm = reactive({ id: '', name: '', timing: 'opening', items: '', is_active: true })
const tplOpen = ref(false)

function editTemplate(t?: Template) {
  Object.assign(tplForm, t
    ? { id: t.id, name: t.name, timing: t.timing, items: t.items.join('\n'), is_active: t.is_active }
    : { id: '', name: '', timing: 'opening', items: '', is_active: true })
  tplOpen.value = true
}

async function saveTemplate() {
  busy.value = true
  error.value = ''
  const body = { name: tplForm.name, timing: tplForm.timing, items: tplForm.items.split('\n').map((s) => s.trim()).filter(Boolean), is_active: tplForm.is_active }
  try {
    if (tplForm.id) await api.put(`/safety/checklists/${tplForm.id}`, body)
    else await api.post('/safety/checklists', body)
    tplOpen.value = false
    await load()
  } catch (e) {
    fail(e, 'Could not save the checklist.')
  } finally {
    busy.value = false
  }
}

watch(tab, () => {
  note.value = ''
  load()
})
onMounted(load)
</script>

<template>
  <AppShell>
    <PageHead title="Food safety" lead="Checklists, fridge temperatures, use-by labels and equipment, recorded as they happen." />
    <SubNav :links="[
      { to: '/safety', label: 'Today' },
      { to: '/safety/checklists', label: 'Checklists' },
      { to: '/safety/equipment', label: 'Equipment and temperatures' },
    ]" />

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <!-- ===== today ===== -->
    <template v-if="tab === 'today' && today">
      <div class="stats">
        <div class="stat" :class="{ warn: today.readings_due }"><b>{{ today.readings_due }}</b><span>temperatures due</span></div>
        <div class="stat" :class="{ danger: today.out_of_range }"><b>{{ today.out_of_range }}</b><span>out of range</span></div>
        <div class="stat" :class="{ danger: today.labels_expired, warn: today.labels_soon }"><b>{{ today.labels_expired }}</b><span>past use-by{{ today.labels_soon ? ` · ${today.labels_soon} soon` : '' }}</span></div>
        <div class="stat" :class="{ warn: today.faults_open }"><b>{{ today.faults_open }}</b><span>open faults</span></div>
      </div>

      <section v-if="doing" class="card doing">
        <h3>{{ doing.name }} checklist</h3>
        <p class="muted">Tick each item. If one could not be done, leave it unticked and say why.</p>
        <ol class="ticks">
          <li v-for="(item, i) in doing.items" :key="i">
            <label class="tick">
              <input v-model="ticks[i].done" type="checkbox" />
              <span>{{ item }}</span>
            </label>
            <input v-if="!ticks[i].done" v-model="ticks[i].note" class="why" maxlength="160" placeholder="Why not done" />
          </li>
        </ol>
        <label class="field">Note (optional)<input v-model="runNote" type="text" maxlength="300" /></label>
        <div class="row">
          <button class="btn-primary" :disabled="busy" @click="saveChecklist">Save checklist</button>
          <button class="btn-quiet" @click="doing = null">Cancel</button>
        </div>
      </section>

      <section class="card">
        <h3>Checklists today</h3>
        <div v-if="!today.checklists.length" class="empty">No checklists set up{{ canManage ? '. Add one under Checklists.' : '.' }}</div>
        <ul class="rows">
          <li v-for="c in today.checklists" :key="c.id">
            <div class="what"><b>{{ c.name }}</b><span class="muted">{{ TIMES[c.timing] }} · {{ c.items.length }} items</span></div>
            <div class="row">
              <span v-if="c.done_by" class="pill" :class="{ warn: !c.all_done }">{{ c.all_done ? 'Done' : 'Done, with gaps' }} · {{ c.done_by }} {{ hhmm(c.done_at!) }}</span>
              <span v-else class="pill neutral">Not done yet</span>
              <button class="btn-quiet btn-small" @click="startChecklist(c)">{{ c.done_by ? 'Do again' : 'Do it' }}</button>
            </div>
          </li>
        </ul>
      </section>

      <section class="card">
        <h3>Temperatures</h3>
        <div v-if="!today.equipment.some((e) => e.holds_food)" class="empty">
          No fridges or freezers set up{{ canManage ? '. Add them under Equipment and temperatures.' : '.' }}
        </div>
        <ul class="rows">
          <li v-for="e in today.equipment.filter((x) => x.holds_food)" :key="e.id">
            <div class="what">
              <b>{{ e.name }}</b>
              <span class="muted">Safe {{ range(e) }}
                <template v-if="e.last_reading_at"> · last {{ e.last_reading?.toFixed(1) }}°C at {{ when(e.last_reading_at) }}</template>
              </span>
            </div>
            <div class="row">
              <span v-if="e.last_in_range === false" class="pill danger">Out of range</span>
              <span v-else-if="e.reading_due" class="pill warn">Reading due</span>
              <span v-else class="pill">OK</span>
              <button class="btn-quiet btn-small" @click="Object.assign(reading, { id: e.id, celsius: '', action: '' })">Record</button>
            </div>
            <div v-if="reading.id === e.id" class="inline-form">
              <label class="field">°C<input v-model="reading.celsius" type="number" step="0.1" inputmode="decimal" autofocus /></label>
              <label v-if="readingOut" class="field grow">Out of range: what did you do?<input v-model="reading.action" type="text" maxlength="200" placeholder="Moved the food, closed the door, called for repair" /></label>
              <button class="btn-primary btn-small" :disabled="busy || String(reading.celsius ?? '').trim() === ''" @click="saveReading">Save</button>
              <button class="btn-quiet btn-small" @click="reading.id = ''">Cancel</button>
            </div>
          </li>
        </ul>
      </section>

      <section class="card">
        <h3>Prepared food and use-by</h3>
        <div class="inline-form">
          <label class="field grow">What<input v-model="label.item" type="text" maxlength="80" placeholder="Cut pineapple" /></label>
          <label class="field">How much<input v-model="label.quantity" type="text" maxlength="40" placeholder="2 tubs" /></label>
          <label class="field">
            Keeps for
            <select v-model="label.hours">
              <option value="4">4 hours</option><option value="8">8 hours</option><option value="24">1 day</option>
              <option value="48">2 days</option><option value="72">3 days</option><option value="120">5 days</option>
            </select>
          </label>
          <button class="btn-primary btn-small" :disabled="busy || label.item.trim().length < 2" @click="addLabel">Label it</button>
        </div>
        <div v-if="!today.labels.length" class="empty">Nothing labelled.</div>
        <ul class="rows">
          <li v-for="l in today.labels" :key="l.id">
            <div class="what"><b>{{ l.item }}</b><span class="muted">{{ l.quantity }} · made {{ when(l.made_at) }} by {{ l.made_by }}</span></div>
            <div class="row">
              <span class="pill" :class="{ danger: l.state === 'expired', warn: l.state === 'soon' }">
                {{ l.state === 'expired' ? 'Past use-by' : 'Use by' }} {{ when(l.use_by) }}
              </span>
              <button v-if="l.state !== 'expired'" class="btn-quiet btn-small" @click="closeLabel(l, 'used')">Used</button>
              <button class="btn-quiet btn-small" @click="closeLabel(l, 'discarded')">Thrown away</button>
            </div>
          </li>
        </ul>
        <p class="muted small">Thrown-away food that came from stock is also recorded as waste under Inventory, so the books see it.</p>
      </section>
    </template>

    <!-- ===== checklists ===== -->
    <template v-if="tab === 'checklists'">
      <section v-if="canManage" class="card">
        <div class="head-row">
          <h3>The checklists</h3>
          <button class="btn-quiet btn-small" @click="editTemplate()">New checklist</button>
        </div>
        <div v-if="tplOpen" class="form-grid">
          <label class="field">Name<input v-model="tplForm.name" type="text" maxlength="80" /></label>
          <label class="field">
            When
            <select v-model="tplForm.timing"><option v-for="(v, k) in TIMES" :key="k" :value="k">{{ v }}</option></select>
          </label>
          <label class="field wide">Items, one per line<textarea v-model="tplForm.items" rows="7"></textarea></label>
          <label class="tick"><input v-model="tplForm.is_active" type="checkbox" /> In use</label>
          <div class="row">
            <button class="btn-primary btn-small" :disabled="busy || !tplForm.name.trim() || !tplForm.items.trim()" @click="saveTemplate">Save</button>
            <button class="btn-quiet btn-small" @click="tplOpen = false">Cancel</button>
          </div>
        </div>
        <ul class="rows">
          <li v-for="t in templates" :key="t.id">
            <div class="what"><b>{{ t.name }}</b><span class="muted">{{ TIMES[t.timing] }} · {{ t.items.length }} items{{ t.is_active ? '' : ' · not in use' }}</span></div>
            <button class="btn-quiet btn-small" @click="editTemplate(t)">Change</button>
          </li>
        </ul>
      </section>

      <section class="card">
        <h3>Done in the last 30 days</h3>
        <div v-if="!runs.length" class="empty">None yet.</div>
        <ul class="rows">
          <li v-for="r in runs" :key="r.id">
            <div class="what">
              <b>{{ r.template_name }} · {{ r.day }}</b>
              <span class="muted">{{ r.done_by }} at {{ hhmm(r.at) }} · {{ r.results.filter((x) => x.done).length }}/{{ r.results.length }} ticked</span>
              <span v-for="x in r.results.filter((y) => !y.done)" :key="x.item" class="warn-note">Not done: {{ x.item }} ({{ x.note }})</span>
              <span v-if="r.note" class="muted">{{ r.note }}</span>
            </div>
            <span class="pill" :class="{ warn: !r.all_done }">{{ r.all_done ? 'All done' : 'Gaps' }}</span>
          </li>
        </ul>
      </section>
    </template>

    <!-- ===== equipment ===== -->
    <template v-if="tab === 'equipment'">
      <section v-if="faults.length" class="card faults">
        <h3>Open faults</h3>
        <ul class="rows">
          <li v-for="f in faults" :key="f.id">
            <div class="what"><b>{{ f.equipment_name }}</b><span>{{ f.description }}</span><span class="muted">{{ f.reported_by }}, {{ when(f.at) }}</span></div>
            <button v-if="canManage" class="btn-quiet btn-small" @click="Object.assign(fixing, { id: f.id, note: '' })">Mark fixed</button>
            <div v-if="fixing.id === f.id" class="inline-form">
              <label class="field grow">What was done<input v-model="fixing.note" type="text" maxlength="300" placeholder="Technician replaced the seal" /></label>
              <button class="btn-primary btn-small" :disabled="busy || fixing.note.trim().length < 3" @click="fixFault">Save</button>
              <button class="btn-quiet btn-small" @click="fixing.id = ''">Cancel</button>
            </div>
          </li>
        </ul>
      </section>

      <section class="card">
        <div class="head-row">
          <h3>Equipment</h3>
          <button v-if="canManage" class="btn-quiet btn-small" @click="editEquipment()">Add equipment</button>
        </div>
        <div v-if="eqOpen" class="form-grid">
          <label class="field">Name<input v-model="eqForm.name" type="text" maxlength="80" placeholder="Drinks fridge" /></label>
          <label class="field">
            Kind
            <select v-model="eqForm.kind"><option v-for="(v, k) in KINDS" :key="k" :value="k">{{ v }}</option></select>
          </label>
          <label class="field">Where<input v-model="eqForm.location" type="text" maxlength="60" /></label>
          <label class="field">Serial number<input v-model="eqForm.serial" type="text" maxlength="60" /></label>
          <label class="field">Lowest safe °C<input v-model="eqForm.temp_min" type="number" step="0.1" :placeholder="eqForm.kind === 'fridge' ? '0' : eqForm.kind === 'freezer' ? '-25' : ''" /></label>
          <label class="field">Highest safe °C<input v-model="eqForm.temp_max" type="number" step="0.1" :placeholder="eqForm.kind === 'fridge' ? '5' : eqForm.kind === 'freezer' ? '-18' : ''" /></label>
          <label class="field">Next service<input v-model="eqForm.service_due" type="date" /></label>
          <label class="field">Note<input v-model="eqForm.note" type="text" maxlength="200" /></label>
          <label class="tick"><input v-model="eqForm.is_active" type="checkbox" /> In use</label>
          <p class="muted small wide">Leave the temperatures empty for a fridge, freezer or hot holding unit to use the usual safe range.</p>
          <div class="row">
            <button class="btn-primary btn-small" :disabled="busy || eqForm.name.trim().length < 2" @click="saveEquipment">Save</button>
            <button class="btn-quiet btn-small" @click="eqOpen = false">Cancel</button>
          </div>
        </div>
        <div v-if="!equipment.length" class="empty">No equipment recorded yet.</div>
        <ul class="rows">
          <li v-for="e in equipment" :key="e.id" :class="{ retired: !e.is_active }">
            <div class="what">
              <b>{{ e.name }}</b>
              <span class="muted">
                {{ KINDS[e.kind] }}<template v-if="e.location"> · {{ e.location }}</template>
                <template v-if="e.holds_food"> · safe {{ range(e) }}</template>
                <template v-if="e.service_due"> · service {{ e.service_due }}</template>
                <template v-if="!e.is_active"> · no longer in use</template>
              </span>
            </div>
            <div class="row">
              <span v-if="e.service_overdue" class="pill warn">Service overdue</span>
              <span class="pill" :class="{ warn: e.state === 'fault', danger: e.state === 'out_of_service' }">{{ STATES[e.state] }}</span>
              <button class="btn-quiet btn-small" @click="Object.assign(faulting, { id: e.id, description: '', out_of_service: false })">Report a fault</button>
              <button v-if="canManage" class="btn-quiet btn-small" @click="editEquipment(e)">Change</button>
            </div>
            <div v-if="faulting.id === e.id" class="inline-form">
              <label class="field grow">What is wrong<input v-model="faulting.description" type="text" maxlength="300" /></label>
              <label class="tick"><input v-model="faulting.out_of_service" type="checkbox" /> Stop using it</label>
              <button class="btn-primary btn-small" :disabled="busy || faulting.description.trim().length < 5" @click="reportFault">Report</button>
              <button class="btn-quiet btn-small" @click="faulting.id = ''">Cancel</button>
            </div>
          </li>
        </ul>
      </section>

      <section class="card">
        <h3>Temperatures, last 30 days</h3>
        <div v-if="!readings.length" class="empty">None recorded yet.</div>
        <div v-else class="table-wrap">
          <table>
            <thead><tr><th>When</th><th>Equipment</th><th>°C</th><th>Safe</th><th>What was done</th><th>By</th></tr></thead>
            <tbody>
              <tr v-for="r in readings" :key="r.id" :class="{ bad: !r.in_range }">
                <td>{{ when(r.at) }}</td><td>{{ r.equipment_name }}</td><td>{{ r.celsius.toFixed(1) }}</td>
                <td>{{ r.safe_range }}</td><td>{{ r.action }}</td><td>{{ r.recorded_by }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="muted small">The printable log for an inspector is under Reports, Temperature log.</p>
      </section>
    </template>
  </AppShell>
</template>

<style scoped>
.card { margin-bottom: 1.1rem; }
.card h3 { margin: 0 0 .8rem; }
.head-row { display: flex; justify-content: space-between; align-items: center; gap: .8rem; flex-wrap: wrap; margin-bottom: .8rem; }
.head-row h3 { margin: 0; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: .8rem; margin-bottom: 1.1rem; }
.stat { background: var(--paper); border: 1px solid var(--line); border-radius: 16px; padding: .9rem 1rem; display: grid; gap: .1rem; }
.stat b { font-family: var(--display); font-weight: 900; font-size: 1.7rem; }
.stat span { color: var(--muted); font-size: .88rem; }
.stat.warn b { color: var(--warn); }
.stat.danger b { color: var(--danger); }
.rows { list-style: none; margin: 0; padding: 0; display: grid; gap: .7rem; }
.rows > li { display: flex; flex-wrap: wrap; gap: .5rem 1rem; align-items: center; justify-content: space-between; border-top: 1px solid var(--line); padding-top: .7rem; }
.rows > li:first-child { border-top: 0; padding-top: 0; }
.rows > li.retired { opacity: .65; }
.what { display: grid; gap: .15rem; min-width: 0; flex: 1 1 260px; overflow-wrap: anywhere; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; }
.inline-form { flex-basis: 100%; display: flex; gap: .6rem; flex-wrap: wrap; align-items: flex-end; margin-bottom: .6rem; }
.inline-form .field { flex: 0 1 140px; }
.inline-form .grow { flex: 1 1 220px; }
.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: .8rem; align-items: end; margin-bottom: 1rem; padding-bottom: 1rem; border-bottom: 1px solid var(--line); }
.form-grid .wide { grid-column: 1 / -1; }
.doing { border-left: 4px solid var(--green); }
.ticks { margin: 0 0 1rem; padding-left: 1.2rem; display: grid; gap: .6rem; }
.tick { display: flex; gap: .6rem; align-items: center; font-weight: 600; min-height: 40px; }
.tick input { width: 22px; height: 22px; flex: none; }
.why { margin: .3rem 0 0 2rem; max-width: calc(100% - 2rem); }
.warn-note { color: var(--warn); font-size: .9rem; }
.faults { border-left: 4px solid var(--warn); }
.small { font-size: .85rem; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: .9rem; }
th, td { text-align: left; padding: .45rem .5rem; border-bottom: 1px solid var(--line); vertical-align: top; }
tr.bad td { color: var(--danger); font-weight: 700; }
</style>
