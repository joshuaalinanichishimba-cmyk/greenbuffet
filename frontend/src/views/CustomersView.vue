<!--
  Everyone who has ever given a phone number, and how full their stamp card is.

  A customer record here is thin on purpose: a number, a name, where they
  live, what they have spent. A restaurant does not need more than that, and
  every extra field is one more thing to keep accurate.
-->
<template>
  <AppShell>
    <h1>Customers & stamps</h1>
    <p class="lead">
      Found by phone number, the same number the kitchen rings and the stamp card is held against.
    </p>

    <div class="panel" style="margin-bottom: 1rem">
      <label class="field">
        Search by name or number
        <input
          v-model="search"
          type="search"
          maxlength="60"
          placeholder="0976… or Mwila"
          @input="debouncedLoad"
        />
      </label>
      <p class="muted" style="margin-top: 0.5rem">{{ rules }}</p>
      <div class="seg" style="margin-top: 0.6rem" role="group" aria-label="Which customers">
        <button type="button" :aria-pressed="!showArchived" @click="showArchived = false; load()">Current</button>
        <button type="button" :aria-pressed="showArchived" @click="showArchived = true; load()">Archived</button>
      </div>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <p v-if="loading" class="muted">Loading…</p>
    <div v-else-if="!customers.length" class="empty">
      No customers yet. They appear here as soon as somebody orders with a phone number.
    </div>

    <div v-else class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Customer</th>
            <th class="hide-small">Area</th>
            <th class="money hide-small">Orders</th>
            <th class="money">Spent</th>
            <th class="money">Stamps</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="person in customers" :key="person.id">
            <td>
              <strong>{{ person.name || 'No name given' }}</strong>
              <span v-if="person.archived" class="pill neutral">Archived</span>
              <div class="muted">{{ person.phone }}</div>
            </td>
            <td class="hide-small">{{ person.area || '—' }}</td>
            <td class="money hide-small">{{ person.orders_count }}</td>
            <td class="money">{{ kwacha(person.spent_ngwee) }}</td>
            <td class="money">
              <strong>{{ person.stamps }} / {{ person.stamps_needed }}</strong>
              <div v-if="person.free_ready" class="muted"><span class="pill">Next one free</span></div>
            </td>
            <td>
              <button class="btn-quiet btn-small" @click="open(person)">Open</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="chosen" class="sheet-back" @click.self="chosen = null">
      <div class="sheet">
        <div class="sheet-head">
          <div>
            <h2>{{ chosen.name || chosen.phone }}</h2>
            <p class="muted">{{ chosen.phone }} · {{ chosen.orders_count }} orders · {{ kwacha(chosen.spent_ngwee) }}</p>
          </div>
          <button class="btn-quiet btn-small" @click="chosen = null">Close</button>
        </div>

        <div class="grid-2">
          <label class="field">Name<input v-model="editName" type="text" maxlength="80" /></label>
          <label class="field">Area<input v-model="editArea" type="text" maxlength="80" /></label>
        </div>
        <label class="field" style="margin-top: 0.7rem">
          Address
          <input v-model="editAddress" type="text" maxlength="200" />
        </label>
        <label class="field" style="margin-top: 0.7rem">
          Note for staff
          <input v-model="editNote" type="text" maxlength="300" placeholder="Always wants extra sauce" />
        </label>
        <div class="row" style="margin-top: 0.8rem">
          <button class="btn-primary" :disabled="busy" @click="saveDetails">Save</button>
        </div>

        <details v-if="canManage" class="manage">
          <summary>Archive, merge or delete</summary>
          <p class="muted small">
            <b>Archive</b> hides {{ chosen.name || 'them' }} from this list; orders and stamps stay, and the till still
            finds the number. <b>Merge</b> is for the same person under two numbers: orders, stamps and totals move to
            the record you keep. <b>Delete</b> is only for a record made by mistake, with no orders or stamps.
          </p>
          <div class="row">
            <button class="btn-quiet btn-small" :disabled="busy" @click="setArchived(!chosen.archived)">
              {{ chosen.archived ? 'Restore' : 'Archive' }}</button>
            <button v-if="!chosen.orders_count && !chosen.stamps" class="btn-quiet btn-small danger" :disabled="busy"
                    @click="removeCustomer">Delete</button>
          </div>
          <div class="merge">
            <label class="field">Merge into (search the record to keep)
              <input v-model="mergeSearch" type="search" maxlength="60" placeholder="Name or number" @input="findMerge" /></label>
            <ul v-if="mergeHits.length" class="hits">
              <li v-for="h in mergeHits" :key="h.id">
                <span>{{ h.name || 'No name' }} · {{ h.phone }} · {{ h.orders_count }} orders</span>
                <button class="btn-quiet btn-small" :disabled="busy" @click="merge(h)">Keep this one</button>
              </li>
            </ul>
          </div>
        </details>

        <h2 style="font-size: 1rem; margin-top: 1.6rem">Stamp card</h2>
        <div class="card-stamps" :aria-label="`${chosen.stamps} of ${chosen.stamps_needed} stamps`">
          <span v-for="n in chosen.stamps_needed" :key="n" class="stamp" :class="{ on: n <= chosen.stamps }">
            {{ n <= chosen.stamps ? '✓' : n }}
          </span>
          <span class="stamp free" :class="{ on: chosen.free_ready }">Free</span>
        </div>
        <p class="muted" style="margin-top: .4rem">
          {{ chosen.free_ready ? 'The next bowl or burrito is free; the till takes it off by itself.' : `${chosen.stamps_needed - chosen.stamps} more paid bowls or burritos until a free one.` }}
        </p>
        <div class="row">
          <label class="field" style="flex: 1">
            Change by
            <input v-model.number="adjustBy" type="number" step="1" />
          </label>
          <label class="field" style="flex: 2">
            Why
            <input v-model="adjustReason" type="text" maxlength="120" placeholder="Paper card brought in with 3 stamps" />
          </label>
        </div>
        <button class="btn-quiet btn-small" style="margin-top: 0.6rem" @click="adjust">
          Apply the change
        </button>

        <div v-if="history.length" class="table-wrap" style="margin-top: 1rem">
          <table>
            <thead>
              <tr><th>When</th><th>Why</th><th class="money">Stamps</th><th class="money">Card</th></tr>
            </thead>
            <tbody>
              <tr v-for="(entry, index) in history" :key="index">
                <td class="muted">{{ at(entry.at) }}</td>
                <td>{{ entry.reason }}</td>
                <td class="money">{{ entry.points > 0 ? '+' : '' }}{{ entry.points }}</td>
                <td class="money">{{ entry.balance_after }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </AppShell>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import { api } from '../services/api'
import { session } from '../stores/session'
import { kwacha } from '../services/money'

interface Customer {
  id: string
  phone: string
  name: string
  email: string
  area: string
  address: string
  note: string
  stamps: number
  stamps_needed: number
  free_ready: boolean
  orders_count: number
  spent_ngwee: number
  last_order_at: string
  archived?: boolean
}

interface Entry {
  points: number
  balance_after: number
  reason: string
  at: string
  by: string
}

const customers = ref<Customer[]>([])
const history = ref<Entry[]>([])
const chosen = ref<Customer | null>(null)
const loading = ref(true)
const error = ref('')
const note = ref('')
const search = ref('')
const rules = ref('')

const editName = ref('')
const editArea = ref('')
const editAddress = ref('')
const editNote = ref('')
const adjustBy = ref(0)
const adjustReason = ref('')

let typing: number | undefined
const showArchived = ref(false)
const busy = ref(false)
const canManage = session.can('customers.manage')
const mergeSearch = ref('')
const mergeHits = ref<Customer[]>([])
let mergeTyping: number | undefined

function findMerge() {
  window.clearTimeout(mergeTyping)
  mergeTyping = window.setTimeout(async () => {
    const term = mergeSearch.value.trim()
    if (term.length < 2) { mergeHits.value = []; return }
    const found = await api.get<Customer[]>(`/customers?search=${encodeURIComponent(term)}&limit=8`).catch(() => [])
    mergeHits.value = found.filter((c) => c.id !== chosen.value?.id)
  }, 250)
}

async function setArchived(archived: boolean) {
  if (!chosen.value || busy.value) return
  busy.value = true
  try {
    chosen.value = await api.post<Customer>(`/customers/${chosen.value.id}/archive`, { archived })
    note.value = archived ? 'Archived. Orders and stamps are kept.' : 'Restored.'
    await load()
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : 'Could not change it.'
  } finally { busy.value = false }
}

async function removeCustomer() {
  if (!chosen.value || busy.value) return
  if (!window.confirm(`Delete ${chosen.value.name || chosen.value.phone}? They have no orders or stamps. This cannot be undone.`)) return
  busy.value = true
  try {
    await api.del(`/customers/${chosen.value.id}`)
    note.value = 'Customer deleted.'
    chosen.value = null
    await load()
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : 'Could not delete.'
  } finally { busy.value = false }
}

async function merge(keep: Customer) {
  const dup = chosen.value
  if (!dup || busy.value) return
  if (!window.confirm(`Merge ${dup.name || dup.phone} (${dup.phone}) into ${keep.name || keep.phone} (${keep.phone})? ${dup.orders_count} order(s) and ${dup.stamps} stamp(s) move across, ${dup.phone} is noted on the kept record, and the duplicate is removed. This cannot be undone.`)) return
  busy.value = true
  try {
    chosen.value = await api.post<Customer>(`/customers/${dup.id}/merge`, { into_id: keep.id })
    mergeSearch.value = ''
    mergeHits.value = []
    note.value = 'Merged.'
    await load()
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : 'Could not merge.'
  } finally { busy.value = false }
}

function at(when: string) {
  return when ? new Date(when).toLocaleString() : ''
}

async function load() {
  try {
    customers.value = await api.get<Customer[]>(
      `/customers?search=${encodeURIComponent(search.value)}${showArchived.value ? '&archived=true' : ''}`,
    )
    error.value = ''
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : 'Could not load customers.'
  } finally {
    loading.value = false
  }
}

function debouncedLoad() {
  window.clearTimeout(typing)
  typing = window.setTimeout(load, 250)
}

async function open(person: Customer) {
  chosen.value = person
  editName.value = person.name
  editArea.value = person.area
  editAddress.value = person.address
  editNote.value = person.note
  adjustBy.value = 0
  adjustReason.value = ''
  history.value = []
  try {
    history.value = await api.get<Entry[]>(`/customers/${person.id}/stamps`)
  } catch {
    /* a missing history is not worth an error on this screen */
  }
}

async function saveDetails() {
  if (!chosen.value) return
  try {
    const updated = await api.patch<Customer>(`/customers/${chosen.value.id}`, {
      name: editName.value,
      area: editArea.value,
      address: editAddress.value,
      note: editNote.value,
    })
    chosen.value = updated
    note.value = 'Saved.'
    await load()
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : 'Could not save.'
  }
}


async function adjust() {
  if (!chosen.value) return
  try {
    const updated = await api.post<Customer>(`/customers/${chosen.value.id}/stamps`, {
      points: adjustBy.value,
      reason: adjustReason.value,
    })
    chosen.value = updated
    history.value = await api.get<Entry[]>(`/customers/${updated.id}/stamps`)
    adjustBy.value = 0
    adjustReason.value = ''
    note.value = 'Stamp card changed.'
    await load()
  } catch (problem) {
    error.value = problem instanceof Error ? problem.message : 'Could not change the card.'
  }
}

onMounted(async () => {
  await load()
  try {
    rules.value = (await api.get<{ summary: string }>('/customers/stamps/rules')).summary
  } catch {
    /* the rules line is a nicety */
  }
})
</script>

<style scoped>
.card-stamps { display: flex; flex-wrap: wrap; gap: .4rem; margin-top: .3rem; }
.stamp { width: 38px; height: 38px; border-radius: 50%; display: grid; place-items: center; border: 2px dashed var(--line); color: var(--muted); font-weight: 800; font-size: .82rem; }
.stamp.on { border-style: solid; border-color: var(--green); background: var(--leaf-soft); color: var(--green-deep); }
.stamp.free { width: auto; padding: 0 .8rem; border-radius: 999px; }
.stamp.free.on { background: var(--green); color: var(--green-ink); }
.manage { margin-top: 1.2rem; border-top: 1px solid var(--line); padding-top: .8rem; }
.manage summary { cursor: pointer; font-weight: 700; }
.merge { margin-top: .8rem; }
.hits { list-style: none; padding: 0; margin: .5rem 0 0; display: grid; gap: .35rem; }
.hits li { display: flex; justify-content: space-between; align-items: center; gap: .6rem; flex-wrap: wrap;
  padding: .45rem .6rem; border: 1px solid var(--line); border-radius: 10px; }
</style>
