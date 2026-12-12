<!--
  My clocking (1.44.0): for everyone who works here, cashier to owner. The
  staff record is made with the account, so there is nothing to wait for.
  Shows who I am, the time in Lusaka, my rota for today, and only the
  buttons that fit where I am now: Clock in; Start break and Clock out;
  End break. Times come from the server's clock, never the phone's.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, ApiError } from '../services/api'
import { session } from '../stores/session'
import Avatar from './Avatar.vue'

interface Row {
  id: string; day: string; clock_in: string; clock_out: string | null; hours: number | null
  break_minutes: number; on_break: boolean; break_started_at: string | null
}
interface Me {
  linked: boolean; name: string; staff_no: string; department: string; job_title: string; photo_id: string | null
  clocked_in: boolean; on_break: boolean; open: Row | null; worked_today_minutes: number; break_today_minutes: number
  schedule: { starts: string; ends: string; station: string }[]; server_time: string; rows: Row[]
}
const emit = defineEmits<{ changed: [] }>()
const me = ref<Me | null>(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const showHistory = ref(false)
const clockNow = ref(new Date())
let timer: number | undefined
let loadedAt = Date.now()

async function load() {
  try {
    me.value = await api.get<Me>('/people/me')
    loadedAt = Date.now()
    error.value = ''
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load your clocking.'
  }
}

const SAID: Record<string, string> = {
  'clock-in': 'Clocked in. Have a good shift.', 'clock-out': 'Clocked out. Thank you.',
  'break-start': 'Break started. Tap End break when you are back.', 'break-end': 'Welcome back.',
}
async function act(what: 'clock-in' | 'clock-out' | 'break-start' | 'break-end') {
  if (busy.value) return   // one press, one record
  if (what === 'clock-out' && !window.confirm('Clock out now?')) return
  busy.value = true
  notice.value = ''
  try {
    await api.post(`/people/${what}`, {})
    notice.value = SAID[what]
    await load()
    emit('changed')
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'That did not go through. Try again.'
    await load()
  } finally {
    busy.value = false
  }
}

const lusaka = (d: Date, o: Intl.DateTimeFormatOptions) => d.toLocaleString('en-GB', { timeZone: 'Africa/Lusaka', ...o })
const time = (iso: string | null) => (iso ? lusaka(new Date(iso), { hour: '2-digit', minute: '2-digit' }) : '–')
const day = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
const hm = (m: number) => `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`

/** Worked today, ticking on while clocked in (and paused on a break). */
const workedNow = computed(() => {
  if (!me.value) return 0
  const extra = me.value.clocked_in && !me.value.on_break ? Math.floor((clockNow.value.getTime() - loadedAt) / 60000) : 0
  return me.value.worked_today_minutes + Math.max(0, extra)
})
const status = computed(() => {
  if (!me.value) return { word: '', tone: '' }
  if (me.value.on_break) return { word: `On a break since ${time(me.value.open?.break_started_at ?? null)}`, tone: 'warn' }
  if (me.value.clocked_in) return { word: `Clocked in since ${time(me.value.open?.clock_in ?? null)}`, tone: 'good' }
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Lusaka' })
  const finished = me.value.rows.find((r) => r.clock_out && r.day === today)
  return finished ? { word: `Clocked out at ${time(finished.clock_out)}`, tone: '' } : { word: 'Not clocked in yet', tone: 'warn' }
})

onMounted(() => {
  load()
  timer = window.setInterval(() => { clockNow.value = new Date() }, 15000)
})
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <p v-if="error" class="error" role="alert">{{ error }}</p>
  <section v-if="me" class="card clock-card" :class="status.tone">
    <div class="who">
      <Avatar :user-id="session.user.value?.id" :name="me.name" :photo-id="me.photo_id" :size="56" />
      <div>
        <b class="nm">{{ me.name }}</b>
        <span class="muted small">Staff no. {{ me.staff_no }}<template v-if="me.job_title"> · {{ me.job_title }}</template><template v-if="me.department"> · {{ me.department }}</template></span>
      </div>
      <div class="now">
        <b>{{ lusaka(clockNow, { hour: '2-digit', minute: '2-digit' }) }}</b>
        <span class="muted small">{{ lusaka(clockNow, { weekday: 'long', day: 'numeric', month: 'long' }) }}</span>
      </div>
    </div>

    <p class="state"><span class="home-dot" :class="{ warn: status.tone === 'warn' }" /> <b>{{ status.word }}</b></p>
    <p class="muted small">
      <template v-if="me.schedule.length">Rota today: {{ me.schedule.map((s) => `${s.starts}–${s.ends}${s.station ? ' (' + s.station + ')' : ''}`).join(', ') }}. </template>
      <template v-else>Not on the rota today. </template>
      Worked today <b>{{ hm(workedNow) }}</b><template v-if="me.break_today_minutes"> · breaks {{ hm(me.break_today_minutes) }}</template>
    </p>

    <div class="acts">
      <button v-if="!me.clocked_in" class="btn-primary big" :disabled="busy" @click="act('clock-in')">Clock in</button>
      <template v-else-if="me.on_break">
        <button class="btn-primary big" :disabled="busy" @click="act('break-end')">End break</button>
      </template>
      <template v-else>
        <button class="btn-outline big" :disabled="busy" @click="act('break-start')">Start break</button>
        <button class="btn-primary big" :disabled="busy" @click="act('clock-out')">Clock out</button>
      </template>
    </div>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <div class="links">
      <RouterLink to="/hours" class="btn-quiet btn-small">Request a correction</RouterLink>
      <RouterLink to="/hours" class="btn-quiet btn-small">Claim overtime</RouterLink>
      <button class="btn-quiet btn-small" @click="showHistory = !showHistory">{{ showHistory ? 'Hide' : 'View' }} my history</button>
    </div>
  </section>

  <section v-if="me && showHistory" class="card">
    <div class="card-head"><h3>My last two weeks</h3></div>
    <p v-if="!me.rows.length" class="home-empty">No clocking yet.</p>
    <ul class="home-list">
      <li v-for="r in me.rows" :key="r.id">
        <div><b>{{ day(r.day) }}</b> <span class="muted">· {{ time(r.clock_in) }} to {{ r.clock_out ? time(r.clock_out) : 'now' }}<template v-if="r.break_minutes"> · break {{ hm(r.break_minutes) }}</template></span></div>
        <b class="num">{{ r.hours !== null ? `${r.hours} h` : 'on now' }}</b>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.clock-card { display: grid; gap: .6rem; }
.clock-card.good { border-left: 4px solid var(--green); }
.clock-card.warn { border-left: 4px solid var(--amber, #c98a1a); }
.who { display: grid; grid-template-columns: auto 1fr auto; gap: .8rem; align-items: center; }
.who > div { display: grid; }
.nm { font-size: 1.1rem; }
.now { text-align: right; }
.now b { font-size: 1.5rem; font-variant-numeric: tabular-nums; }
.state { display: flex; align-items: center; gap: .5rem; margin: .2rem 0 0; font-size: 1.05rem; }
.acts { display: flex; gap: .7rem; flex-wrap: wrap; }
.big { min-height: 52px; min-width: 150px; font-size: 1.05rem; flex: 1 1 150px; }
.links { display: flex; gap: .4rem; flex-wrap: wrap; }
@media (max-width: 520px) {
  .who { grid-template-columns: auto 1fr; }
  .now { grid-column: 1 / -1; text-align: left; display: flex; gap: .5rem; align-items: baseline; }
}
</style>
