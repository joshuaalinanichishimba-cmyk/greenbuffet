<!--
  Two panels the owner and manager get under the demo's Overview:
  the month so far, and the team today. Each loads only when the account's
  permissions allow it, and simply stays hidden otherwise.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Icon from './Icon.vue'
import Spark from './Spark.vue'
import { api } from '../services/api'
import { kwacha, kwachaShort } from '../services/money'
import { stockAmount } from '../services/quantities'
import { session } from '../stores/session'

interface Month {
  month_label: string
  days: number
  sales_ngwee: number
  sales_change: number | null
  orders: number
  orders_change: number | null
  daily_average_ngwee: number
  by_day: number[]
  best_day: { day: string; sales_ngwee: number } | null
  profit: { income_ngwee: number; gross_margin_percent: number; profit_ngwee: number } | null
}
interface Team {
  staff: number
  on: { name: string; job: string; since: string }[]
  done: { name: string; job: string; since: string; until: string }[]
  not_in: { name: string; job: string }[]
  on_leave: { name: string; job: string }[]
  leave_pending: { name: string; kind: string; days: number; from: string; to: string }[]
  leave_pending_count: number
}

interface Store {
  value_ngwee: number; low_count: number; below_zero: number; on_order_count: number
  low: { name: string; unit: string; on_hand_milli: number; reorder_milli: number }[]
}
interface System {
  users_active: number; must_change: number; failed_24h: number; locked: string[]
  backup: { at: string; age_hours: number; count: number } | null
}
const store = ref<Store | null>(null)
const system = ref<System | null>(null)
const showStore = computed(() => session.canAny('inventory.view', 'inventory.adjust', 'purchases.manage'))
const showSystem = computed(() => session.canAny('staff.manage', 'settings.edit'))

interface Security {
  warnings: string[]
  failed_sign_ins: { total: number; accounts: { email: string; count: number }[] }
  accounts: { active: number; suspended: number; archived: number }
  two_step: { required: number; set_up: number; missing: string[]; test_mode: boolean }
  sessions: { open: number; started_this_week: number }
  security_events: Record<string, number>
  open_incidents: number
}
interface Safety {
  readings_due: number; out_of_range: number; faults_open: number; labels_expired: number; labels_soon: number
  checklists: { name: string; done_by: string | null; all_done: boolean | null }[]
}
const security = ref<Security | null>(null)
const safety = ref<Safety | null>(null)
const showSecurity = computed(() => session.can('security.manage'))
const showSafety = computed(() => session.can('safety.manage'))

const month = ref<Month | null>(null)
const team = ref<Team | null>(null)
const showMonth = computed(() => session.canAny('reports.view', 'books.view'))
const showTeam = computed(() => session.canAny('hr.view', 'attendance.manage'))

onMounted(async () => {
  if (showMonth.value) month.value = await api.get<Month>('/home/month').catch(() => null)
  if (showTeam.value) team.value = await api.get<Team>('/home/team').catch(() => null)
  if (showStore.value) store.value = await api.get<Store>('/home/stock').catch(() => null)
  if (showSystem.value) system.value = await api.get<System>('/home/system').catch(() => null)
  if (showSecurity.value) security.value = await api.get<Security>('/owner/security-summary').catch(() => null)
  if (showSafety.value) safety.value = await api.get<Safety>('/safety/today').catch(() => null)
})
</script>

<template>
  <div v-if="month || team || store || system || security || safety" class="extras">
    <section v-if="security" class="card">
      <div class="card-head">
        <div>
          <h3>Security this week</h3>
          <p class="muted small">{{ security.accounts.active }} active accounts · {{ security.sessions.open }} signed in now</p>
        </div>
        <RouterLink to="/team">Team</RouterLink>
      </div>
      <p v-for="w in security.warnings" :key="w" class="info-note">{{ w }}</p>
      <ul class="home-list">
        <li><span>Two-step sign-in (owners and IT)</span><b class="num" :class="security.two_step.missing.length ? 'bad' : 'good'">{{ security.two_step.set_up }} of {{ security.two_step.required }}</b></li>
        <li><span>Wrong passwords</span><b class="num">{{ security.failed_sign_ins.total }}</b></li>
        <li v-for="a in security.failed_sign_ins.accounts.slice(0, 3)" :key="a.email" class="sub"><span class="muted">{{ a.email }}</span><span class="muted">{{ a.count }}</span></li>
        <li><span>New sign-ins on devices</span><b class="num">{{ security.sessions.started_this_week }}</b></li>
        <li><span>Suspended accounts</span><b class="num">{{ security.accounts.suspended }}</b></li>
        <li v-if="security.security_events.high || security.security_events.medium">
          <span>Security events to review</span>
          <b class="num bad">{{ (security.security_events.high ?? 0) + (security.security_events.medium ?? 0) }}</b>
        </li>
        <li v-if="security.open_incidents"><span>Open incidents</span><b class="num bad">{{ security.open_incidents }}</b></li>
      </ul>
    </section>

    <section v-if="safety" class="card">
      <div class="card-head">
        <div>
          <h3>Food safety today</h3>
          <p class="muted small">{{ safety.checklists.filter((c) => c.done_by).length }} of {{ safety.checklists.length }} checklists done</p>
        </div>
        <RouterLink to="/safety">Food safety</RouterLink>
      </div>
      <ul class="home-list">
        <li><span>Temperatures due</span><b class="num" :class="safety.readings_due ? 'bad' : 'good'">{{ safety.readings_due }}</b></li>
        <li><span>Out of range</span><b class="num" :class="safety.out_of_range ? 'bad' : 'good'">{{ safety.out_of_range }}</b></li>
        <li><span>Past use-by</span><b class="num" :class="safety.labels_expired ? 'bad' : 'good'">{{ safety.labels_expired }}</b></li>
        <li><span>Open equipment faults</span><b class="num" :class="safety.faults_open ? 'bad' : ''">{{ safety.faults_open }}</b></li>
        <li v-for="c in safety.checklists" :key="c.name" class="sub">
          <span class="muted">{{ c.name }}</span><span class="muted">{{ c.done_by ? (c.all_done ? 'done' : 'done, with gaps') : 'not done' }}</span>
        </li>
      </ul>
    </section>

    <section v-if="month" class="card">
      <div class="card-head">
        <div>
          <h3>{{ month.month_label }} so far</h3>
          <p class="muted small">{{ month.days }} day{{ month.days === 1 ? '' : 's' }}, against the same days last month</p>
        </div>
        <RouterLink to="/reports">Analytics</RouterLink>
      </div>
      <div class="month-top">
        <div>
          <span class="month-big">{{ kwachaShort(month.sales_ngwee) }}</span>
          <span v-if="month.sales_change !== null" class="delta" :class="{ down: month.sales_change < 0 }">
            <Icon :name="month.sales_change < 0 ? 'down' : 'up'" />{{ Math.abs(month.sales_change) }}%
          </span>
        </div>
        <div class="month-spark"><Spark :values="month.by_day" /></div>
      </div>
      <ul class="home-list">
        <li><span>Paid orders</span><b class="num">{{ month.orders }}</b></li>
        <li><span>Average day</span><b class="num">{{ kwacha(month.daily_average_ngwee) }}</b></li>
        <li v-if="month.best_day"><span>Best day · {{ month.best_day.day }}</span><b class="num">{{ kwacha(month.best_day.sales_ngwee) }}</b></li>
        <li v-if="month.profit">
          <span>Profit in the books · {{ month.profit.gross_margin_percent }}% margin</span>
          <b class="num" :class="month.profit.profit_ngwee < 0 ? 'bad' : 'good'">{{ kwacha(month.profit.profit_ngwee) }}</b>
        </li>
      </ul>
    </section>

    <section v-if="team" class="card">
      <div class="card-head">
        <div>
          <h3>The team today</h3>
          <p class="muted small">{{ team.on.length }} of {{ team.staff }} clocked in</p>
        </div>
        <RouterLink to="/people">People</RouterLink>
      </div>
      <p v-if="!team.staff" class="home-empty">No staff on the list yet. Add them under People.</p>
      <ul class="home-list">
        <li v-for="p in team.on" :key="'on' + p.name" class="with-icon">
          <span class="home-dot" />
          <div><b>{{ p.name }}</b> <span class="muted">· {{ p.job }}</span></div>
          <span class="muted">since {{ p.since }}</span>
        </li>
        <li v-for="p in team.done" :key="'done' + p.name" class="with-icon">
          <span class="home-dot off" />
          <div>{{ p.name }} <span class="muted">· {{ p.job }}</span></div>
          <span class="muted">{{ p.since }}–{{ p.until }}</span>
        </li>
        <li v-for="p in team.on_leave" :key="'leave' + p.name" class="with-icon">
          <span class="home-dot off" />
          <div>{{ p.name }} <span class="muted">· {{ p.job }}</span></div>
          <span class="tag">On leave</span>
        </li>
        <li v-for="p in team.not_in" :key="'off' + p.name" class="with-icon">
          <span class="home-dot off" />
          <div class="muted">{{ p.name }} · {{ p.job }}</div>
          <span class="muted">not in</span>
        </li>
      </ul>
      <p v-if="team.leave_pending_count" class="info-note pending">
        {{ team.leave_pending_count }} leave request{{ team.leave_pending_count === 1 ? '' : 's' }} waiting:
        {{ team.leave_pending.map((l) => `${l.name}, ${l.from}${l.from !== l.to ? '–' + l.to : ''}`).join('; ') }}.
        <RouterLink to="/people">Decide</RouterLink>
      </p>
    </section>
    <section v-if="store" class="card">
      <div class="card-head">
        <div>
          <h3>Store room</h3>
          <p class="muted small">{{ kwachaShort(store.value_ngwee) }} of stock · {{ store.on_order_count }} order{{ store.on_order_count === 1 ? '' : 's' }} waiting to arrive</p>
        </div>
        <RouterLink to="/stock">Inventory</RouterLink>
      </div>
      <p v-if="store.below_zero" class="info-note">{{ store.below_zero }} item{{ store.below_zero === 1 ? ' shows' : 's show' }} less than nothing: a count puts it right.</p>
      <p v-if="!store.low.length" class="home-empty">Everything is above its reorder level.</p>
      <ul class="home-list">
        <li v-for="r in store.low.slice(0, 5)" :key="r.name">
          <span>{{ r.name }}</span>
          <b class="num" :class="{ bad: r.on_hand_milli <= 0 }">{{ stockAmount(r.unit, r.on_hand_milli) }} <span class="muted">of {{ stockAmount(r.unit, r.reorder_milli) }}</span></b>
        </li>
      </ul>
      <p v-if="store.low_count > 5" class="muted small">and {{ store.low_count - 5 }} more on the shopping list.</p>
    </section>

    <section v-if="system" class="card">
      <div class="card-head">
        <div>
          <h3>System</h3>
          <p class="muted small">{{ system.users_active }} active accounts</p>
        </div>
        <RouterLink to="/activity">Activity log</RouterLink>
      </div>
      <ul class="home-list">
        <li>
          <span>Last backup</span>
          <b class="num" :class="{ bad: !system.backup || system.backup.age_hours > 26 }">{{ system.backup ? system.backup.at : 'None yet' }}</b>
        </li>
        <li><span>Wrong passwords, last 24 hours</span><b class="num" :class="{ bad: system.failed_24h > 10 }">{{ system.failed_24h }}</b></li>
        <li><span>Still on a temporary password</span><b class="num" :class="{ bad: system.must_change }">{{ system.must_change }}</b></li>
      </ul>
      <p v-if="system.locked.length" class="info-note">Locked out for 15 minutes: {{ system.locked.join(', ') }}</p>
      <p v-if="!system.backup || system.backup.age_hours > 26" class="info-note">Take a backup from Settings, and check the nightly one is scheduled.</p>
    </section>
  </div>
</template>

<style scoped>
.extras { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); margin-top: 1rem; align-items: start; }
.month-top { display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; margin-bottom: .4rem; }
.month-big { font-family: var(--display); font-weight: 900; font-size: 1.9rem; margin-right: .5rem; }
.month-spark { width: 160px; max-width: 45%; overflow: hidden; }
.month-spark :deep(svg) { width: 100%; display: block; }
.pending { margin: .8rem 0 0; }
.home-list li.sub { font-size: .88rem; padding-top: 0; }
</style>
