<!--
  Card machines and mobile money requests, under Payments.

  Card machines: the business lists the machines on its counter so each card
  payment says which machine took it, and the day's card takings can be set
  against each machine's own settlement slip. The machines are not connected
  to this system; the card number and PIN only ever go into the machine.

  Mobile money requests: every request sent to a customer's phone through
  Lenco, newest first, with the ones a manager must look at on top.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ApiError, api, type CardTerminal, type CardTotal, type LencoCollection } from '../services/api'
import { kwacha } from '../services/money'
import { session } from '../stores/session'

const machines = ref<CardTerminal[]>([])
const totals = ref<CardTotal[]>([])
const requests = ref<LencoCollection[]>([])
const lencoOn = ref(false)
const lencoMode = ref('off')
const error = ref('')
const form = reactive({ id: '', name: '', bank: '', terminal_number: '', is_active: true, open: false, saving: false })
const mayManage = computed(() => session.can('settings.edit') || session.can('payments.confirm'))

const STATE: Record<string, string> = {
  requested: 'Sending', pending: 'Waiting for customer', 'pay-offline': 'Waiting for customer', applying: 'Recording',
  successful: 'Paid', failed: 'Not paid', needs_attention: 'Needs a manager', abandoned: 'Stopped waiting',
}
const attention = computed(() => requests.value.filter((r) => r.status === 'needs_attention'))

async function load() {
  error.value = ''
  try {
    machines.value = await api.cardTerminals(true)
    totals.value = (await api.cardTotals()).machines
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the card machines.'
  }
  try {
    const st = await api.lencoStatus()
    lencoOn.value = st.enabled
    lencoMode.value = st.mode
    if (st.enabled) requests.value = await api.lencoCollections(7)
  } catch {
    lencoOn.value = false
  }
}
onMounted(load)

function edit(m?: CardTerminal) {
  Object.assign(form, m
    ? { id: m.id, name: m.name, bank: m.bank, terminal_number: m.terminal_number, is_active: m.is_active }
    : { id: '', name: '', bank: '', terminal_number: '', is_active: true })
  form.open = true
}

async function save() {
  if (form.name.trim().length < 2) {
    error.value = 'Give the machine a name the cashiers will recognise, for example "Front counter".'
    return
  }
  form.saving = true
  error.value = ''
  const body = { name: form.name.trim(), bank: form.bank.trim(), terminal_number: form.terminal_number.trim(), is_active: form.is_active }
  try {
    if (form.id) await api.changeCardTerminal(form.id, body)
    else await api.addCardTerminal(body)
    form.open = false
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save the machine.'
  } finally {
    form.saving = false
  }
}

const when = (iso: string) => new Date(iso).toLocaleString('en-GB', {
  day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka' })
</script>

<template>
  <section class="card block">
    <div class="head">
      <div>
        <h2>Card machines</h2>
        <p class="muted small">The machines on the counter. Each card payment records which one took it, so the
          day's card takings can be checked against each machine's settlement slip.</p>
      </div>
      <button v-if="mayManage" class="btn-outline btn-small" @click="edit()">Add a machine</button>
    </div>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="!machines.length" class="muted">
      No machines listed. Card payments still work: the cashier types the approval code from the slip.
      Add the machines to know which one took each payment.
    </p>
    <ul v-else class="rows">
      <li v-for="m in machines" :key="m.id" :class="{ off: !m.is_active }">
        <div>
          <b>{{ m.name }}</b>
          <span class="muted small">{{ [m.bank, m.terminal_number && `TID ${m.terminal_number}`].filter(Boolean).join(' · ') || 'No bank details' }}</span>
          <span v-if="!m.is_active" class="pill neutral">Not in use</span>
        </div>
        <div class="right">
          <span class="muted small">Today:
            <b>{{ kwacha(totals.find((t) => t.terminal_id === m.id)?.taken_ngwee ?? 0) }}</b>
            ({{ totals.find((t) => t.terminal_id === m.id)?.payments ?? 0 }})</span>
          <button v-if="mayManage" class="btn-quiet btn-small" @click="edit(m)">Change</button>
        </div>
      </li>
    </ul>
    <p v-if="totals.some((t) => t.terminal_id === null)" class="muted small">
      Card payments today with no machine chosen:
      <b>{{ kwacha(totals.find((t) => t.terminal_id === null)?.taken_ngwee ?? 0) }}</b>
    </p>

    <div v-if="form.open" class="sheet-back" @click.self="form.open = false">
      <section class="sheet">
        <div class="sheet-head">
          <h2>{{ form.id ? 'Change the card machine' : 'Add a card machine' }}</h2>
          <button class="btn-quiet btn-small" @click="form.open = false">Close</button>
        </div>
        <label class="field">Name the cashiers will see
          <input v-model="form.name" type="text" maxlength="40" placeholder="Front counter" />
        </label>
        <label class="field" style="margin-top: .7rem">Bank or card company
          <input v-model="form.bank" type="text" maxlength="60" placeholder="Zanaco, Stanbic, FNB" />
        </label>
        <label class="field" style="margin-top: .7rem">Terminal number (TID, on the slip)
          <input v-model="form.terminal_number" type="text" maxlength="40" placeholder="optional" />
        </label>
        <label v-if="form.id" class="switch" style="margin-top: .7rem">
          <input v-model="form.is_active" type="checkbox" /> In use
        </label>
        <p class="muted small">The machine is not connected to this system. Customers put their card and PIN into the
          machine only; the cashier types the approval code from the slip.</p>
        <div class="row end">
          <button class="btn-quiet" @click="form.open = false">Cancel</button>
          <button class="btn-primary" :disabled="form.saving" @click="save">Save</button>
        </div>
      </section>
    </div>
  </section>

  <section class="card block">
    <div class="head">
      <div>
        <h2>Mobile money requests</h2>
        <p v-if="lencoOn" class="muted small">Requests sent to customers' phones through Lenco ({{ lencoMode }}), last 7 days.</p>
        <p v-else class="muted small">Lenco is not switched on yet, so mobile money is taken by typing the
          transaction number. Once the Lenco key is added, the till sends the request to the customer's phone.</p>
      </div>
    </div>
    <p v-if="attention.length" class="warn-note">
      {{ attention.length }} request{{ attention.length === 1 ? '' : 's' }} need a manager: money arrived that could not
      go on its order (usually because the order was paid another way). Check with the customer and refund through Lenco.
    </p>
    <ul v-if="requests.length" class="rows">
      <li v-for="r in requests" :key="r.id">
        <div>
          <b>{{ r.order_number }}</b>
          <span class="muted small">{{ when(r.created_at) }} · {{ r.operator }} …{{ r.phone_last4 }} · {{ r.created_by }}</span>
          <span v-if="r.reason && r.status !== 'successful'" class="muted small">{{ r.reason }}</span>
        </div>
        <div class="right">
          <b>{{ kwacha(r.amount_ngwee) }}</b>
          <span class="pill" :class="{ warn: r.status === 'needs_attention', neutral: ['failed', 'abandoned'].includes(r.status) }">
            {{ STATE[r.status] ?? r.status }}</span>
        </div>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.block { margin-top: 1rem; }
.head { display: flex; justify-content: space-between; align-items: flex-start; gap: .8rem; flex-wrap: wrap; margin-bottom: .6rem; }
.head h2 { margin: 0 0 .2rem; }
.small { font-size: .84rem; display: block; }
.rows { list-style: none; margin: 0; padding: 0; display: grid; gap: .1rem; }
.rows li { display: flex; justify-content: space-between; align-items: center; gap: .8rem; padding: .6rem 0; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.rows li.off { opacity: .6; }
.right { display: flex; align-items: center; gap: .6rem; }
.row.end { display: flex; justify-content: flex-end; gap: .5rem; margin-top: 1rem; }
</style>
