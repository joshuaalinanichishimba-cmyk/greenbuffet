<!--
  Bank reconciliation.

  Simple version: bring in the bank's statement, tick each line against the
  entry in the books that it is, record what only the bank knew (charges,
  transfers, interest), then enter the statement's closing balance. The
  screen shows whether everything is explained. Someone other than the
  person who prepared it approves it, and a difference that cannot be
  explained needs an owner and a written reason. After approval the matched
  lines up to that date are locked.

  Nothing here changes a sale or a payment. A match only points a statement
  line at entries already in the books.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import { ApiError, api } from '../services/api'
import { lusakaToday } from '../components/analytics/format'
import { kwacha, toNgwee } from '../services/money'
import { session } from '../stores/session'

interface Account {
  id: string; name: string; ledger_code: string; ledger_name: string; institution: string; number_last4: string
  is_active: boolean; unmatched_lines: number; last_reconciled: string | null
}
interface Line {
  id: string; line_date: string; description: string; reference: string; amount_ngwee: number; balance_ngwee: number | null
  matched_ngwee: number; status: string; locked: boolean; entered_by_hand: boolean
}
interface Ledger {
  journal_line_id: string; entry_number: string; entry_date: string; memo: string; amount_ngwee: number
  matched_ngwee: number; remaining_ngwee: number
}
interface Recon {
  id: string; statement_date: string; statement_balance_ngwee: number; ledger_balance_ngwee: number
  unmatched_statement_ngwee: number; unmatched_ledger_ngwee: number; difference_ngwee: number; status: string
  note: string; prepared_by: string; approved_by: string | null; approved_at: string | null; created_at: string; can_approve: boolean
}
interface BookAccount { code: string; name: string; type: string }

const MONEY = ['1005', '1010', '1020', '1030', '1040', '1050']
const accounts = ref<Account[]>([])
const books = ref<BookAccount[]>([])
const chosen = ref('')
const lines = ref<Line[]>([])
const ledger = ref<Ledger[]>([])
const recons = ref<Recon[]>([])
const error = ref('')
const note = ref('')
const busy = ref(false)
const showAll = ref(false)
const isOwner = computed(() => session.user.value?.role_id === 'owner')
const canApprove = computed(() => session.canAny('bank.approve'))

const account = computed(() => accounts.value.find((a) => a.id === chosen.value) ?? null)
const shown = computed(() => (showAll.value ? lines.value : lines.value.filter((l) => l.status !== 'matched')))
const freeMoney = computed(() => books.value.filter((b) => MONEY.includes(b.code) && !accounts.value.some((a) => a.ledger_code === b.code)))
const otherMoney = computed(() => books.value.filter((b) => MONEY.includes(b.code) && b.code !== account.value?.ledger_code))
const incomeOrCost = computed(() => books.value.filter((b) => ['income', 'expense'].includes(b.type) && !['4000', '5000', '6000'].includes(b.code)))
const bookName = (code: string) => books.value.find((b) => b.code === code)?.name ?? code

const adding = reactive({ open: false, name: '', ledger_code: '', institution: '', number_last4: '' })
const manual = reactive({ open: false, line_date: lusakaToday(), description: '', reference: '', amount: '', out: true })
// The statement line being worked on, and what has been ticked against it.
const working = reactive({ id: '', picks: [] as string[], suggestions: [] as Ledger[], kind: '', account_code: '', memo: '' })
const prep = reactive({ statement_date: lusakaToday(), balance: '', note: '' })
const approving = reactive({ id: '', note: '' })

const workingLine = computed(() => lines.value.find((l) => l.id === working.id) ?? null)
const candidates = computed(() => {
  // Suggestions first, then everything else in the books that is still open.
  const seen = new Set(working.suggestions.map((s) => s.journal_line_id))
  return [...working.suggestions, ...ledger.value.filter((l) => !seen.has(l.journal_line_id) && l.remaining_ngwee !== 0)]
})
const picked = computed(() =>
  candidates.value.filter((c) => working.picks.includes(c.journal_line_id)).reduce((s, c) => s + c.remaining_ngwee, 0))

const day = (d: string | null) => (d ? new Date(`${d.slice(0, 10)}T12:00:00`).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }) : '')
const signed = (n: number) => (n < 0 ? `−${kwacha(-n)}` : kwacha(n))

function fail(e: unknown, fallback: string) {
  error.value = e instanceof ApiError ? e.message : fallback
}

async function loadAccounts() {
  try {
    const [a, b] = await Promise.all([api.get<Account[]>('/bank/accounts'), api.get<BookAccount[]>('/books/accounts')])
    accounts.value = a
    books.value = b
    if (!chosen.value && a.length) chosen.value = a[0].id
  } catch (e) {
    fail(e, 'Could not load the bank accounts.')
  }
}

async function loadAccount() {
  if (!chosen.value) return
  try {
    const [l, g, r] = await Promise.all([
      api.get<Line[]>(`/bank/accounts/${chosen.value}/lines`),
      api.get<Ledger[]>(`/bank/accounts/${chosen.value}/ledger`),
      api.get<Recon[]>(`/bank/accounts/${chosen.value}/reconciliations`),
    ])
    lines.value = l
    ledger.value = g
    recons.value = r
  } catch (e) {
    fail(e, 'Could not load that account.')
  }
}

async function refresh() {
  await loadAccounts()
  await loadAccount()
}

async function run(job: () => Promise<unknown>, done: string, fallback: string) {
  busy.value = true
  error.value = ''
  note.value = ''
  try {
    await job()
    note.value = done
    await refresh()
  } catch (e) {
    fail(e, fallback)
  } finally {
    busy.value = false
  }
}

function addAccount() {
  return run(async () => {
    const a = await api.post<Account>('/bank/accounts', {
      name: adding.name, ledger_code: adding.ledger_code, institution: adding.institution, number_last4: adding.number_last4,
    })
    chosen.value = a.id
    Object.assign(adding, { open: false, name: '', ledger_code: '', institution: '', number_last4: '' })
  }, 'Account added.', 'Could not add the account.')
}

async function importFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || !chosen.value) return
  busy.value = true
  error.value = ''
  try {
    const out = await api.upload<{ added: number; already_there: number }>(`/bank/accounts/${chosen.value}/import`, file)
    note.value = `${out.added} line${out.added === 1 ? '' : 's'} added` +
      (out.already_there ? `, ${out.already_there} already here from an earlier statement.` : '.')
    await refresh()
  } catch (e) {
    fail(e, 'Could not read that statement.')
  } finally {
    busy.value = false
  }
}

function addManual() {
  const amount = toNgwee(manual.amount)
  if (!amount) {
    error.value = 'Type the amount, such as 35.00.'
    return
  }
  return run(async () => {
    await api.post(`/bank/accounts/${chosen.value}/lines`, {
      line_date: manual.line_date, description: manual.description, reference: manual.reference,
      amount_ngwee: manual.out ? -amount : amount,
    })
    Object.assign(manual, { open: false, description: '', reference: '', amount: '' })
  }, 'Line added.', 'Could not add the line.')
}

async function open(line: Line) {
  if (working.id === line.id) {
    working.id = ''
    return
  }
  Object.assign(working, { id: line.id, picks: [], suggestions: [], kind: '', account_code: '', memo: '' })
  try {
    working.suggestions = await api.get<Ledger[]>(`/bank/lines/${line.id}/suggestions`)
    if (working.suggestions.length === 1 && working.suggestions[0].remaining_ngwee === line.amount_ngwee) {
      working.picks = [working.suggestions[0].journal_line_id]
    }
  } catch (e) {
    fail(e, 'Could not look for matches.')
  }
}

function match() {
  return run(async () => {
    await api.post(`/bank/lines/${working.id}/match`, { journal_line_ids: working.picks })
    working.id = ''
  }, 'Matched.', 'Could not match that.')
}

function recordLine() {
  return run(async () => {
    await api.post(`/bank/lines/${working.id}/record`, { kind: working.kind, account_code: working.account_code, memo: working.memo })
    working.id = ''
  }, 'Recorded in the books and matched.', 'Could not record that.')
}

function unmatch(line: Line) {
  return run(() => api.post(`/bank/lines/${line.id}/unmatch`), 'Unmatched.', 'Could not unmatch that.')
}

function prepare() {
  const balance = toNgwee(prep.balance.replace(/^-/, ''))
  if (balance === null) {
    error.value = 'Type the closing balance from the statement, such as 2650.00.'
    return
  }
  const negative = prep.balance.trim().startsWith('-')
  return run(async () => {
    await api.post(`/bank/accounts/${chosen.value}/reconciliations`, {
      statement_date: prep.statement_date, statement_balance_ngwee: negative ? -balance : balance, note: prep.note,
    })
    Object.assign(prep, { balance: '', note: '' })
  }, 'Prepared. Someone else now approves it.', 'Could not prepare it.')
}

function approve(r: Recon) {
  return run(async () => {
    await api.post(`/bank/reconciliations/${r.id}/approve`, { note: approving.id === r.id ? approving.note : '' })
    Object.assign(approving, { id: '', note: '' })
  }, 'Approved. Matched lines up to that date are now locked.', 'Could not approve it.')
}

const STATUS: Record<string, string> = { prepared: 'Waiting for approval', approved: 'Approved', superseded: 'Replaced by a later one' }

watch(chosen, () => {
  working.id = ''
  loadAccount()
})
onMounted(refresh)
</script>

<template>
  <AppShell>
    <PageHead title="Bank reconciliation" lead="Tick the bank's statement against the books, and explain anything left over." />
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <section class="card">
      <div class="top">
        <label v-if="accounts.length" class="field">Account
          <select v-model="chosen">
            <option v-for="a in accounts" :key="a.id" :value="a.id">{{ a.name }}{{ a.number_last4 ? ` ····${a.number_last4}` : '' }}</option>
          </select>
        </label>
        <div v-if="account" class="facts muted small">
          <span>In the books as {{ account.ledger_code }} {{ account.ledger_name }}</span>
          <span>{{ account.unmatched_lines }} line{{ account.unmatched_lines === 1 ? '' : 's' }} to match</span>
          <span>Last reconciled {{ account.last_reconciled ? day(account.last_reconciled) : 'never' }}</span>
        </div>
        <button class="btn-quiet btn-small" @click="adding.open = !adding.open">Add an account</button>
      </div>
      <div v-if="adding.open || !accounts.length" class="form">
        <label class="field">Name<input v-model="adding.name" type="text" maxlength="80" placeholder="Zanaco current account" /></label>
        <label class="field">In the books
          <select v-model="adding.ledger_code">
            <option value="" disabled>Choose</option>
            <option v-for="b in freeMoney" :key="b.code" :value="b.code">{{ b.code }} {{ b.name }}</option>
          </select>
        </label>
        <label class="field">Bank or provider<input v-model="adding.institution" type="text" maxlength="80" /></label>
        <label class="field">Last four digits<input v-model="adding.number_last4" type="text" inputmode="numeric" maxlength="4" pattern="\d{4}" /></label>
        <div class="actions">
          <button class="btn-primary" :disabled="busy || adding.name.trim().length < 2 || !adding.ledger_code" @click="addAccount">Add</button>
        </div>
        <p class="muted small wide">Only the last four digits of the account number are kept.</p>
      </div>
    </section>

    <template v-if="account">
      <section class="card">
        <div class="head">
          <h3>Statement lines</h3>
          <div class="row">
            <label class="toggle small"><input v-model="showAll" type="checkbox" /> Show matched lines too</label>
            <label class="btn-quiet btn-small file">Bring in a statement (CSV)
              <input type="file" accept=".csv,text/csv" :disabled="busy" @change="importFile" />
            </label>
            <button class="btn-quiet btn-small" @click="manual.open = !manual.open">Type a line</button>
          </div>
        </div>
        <p class="muted small">
          Most banks offer the statement as a CSV download. It needs a date column and either an amount column or
          separate money out and money in columns. A file already brought in is refused, and lines that overlap an
          earlier statement are kept once.
        </p>
        <div v-if="manual.open" class="form">
          <label class="field">Date<input v-model="manual.line_date" type="date" /></label>
          <label class="field">Description<input v-model="manual.description" type="text" maxlength="200" /></label>
          <label class="field">Reference<input v-model="manual.reference" type="text" maxlength="80" /></label>
          <label class="field">Amount (K)<input v-model="manual.amount" type="text" inputmode="decimal" placeholder="35.00" /></label>
          <label class="field">Direction
            <select v-model="manual.out"><option :value="true">Money out</option><option :value="false">Money in</option></select>
          </label>
          <div class="actions"><button class="btn-primary" :disabled="busy || !manual.description.trim()" @click="addManual">Add the line</button></div>
        </div>

        <div v-if="!shown.length" class="empty">{{ lines.length ? 'Every line is matched.' : 'No statement lines yet.' }}</div>
        <ul class="rows">
          <li v-for="l in shown" :key="l.id" :class="{ open: working.id === l.id }">
            <div class="what">
              <span><b>{{ day(l.line_date) }}</b> · {{ l.description }}<template v-if="l.reference"> · {{ l.reference }}</template></span>
              <span class="muted small">
                <template v-if="l.status === 'matched'">Matched</template>
                <template v-else-if="l.matched_ngwee">Part matched: {{ signed(l.matched_ngwee) }}</template>
                <template v-else>Not matched</template>
                <template v-if="l.locked"> · locked by an approved reconciliation</template>
                <template v-if="l.entered_by_hand"> · typed in</template>
              </span>
            </div>
            <span class="amount" :class="{ out: l.amount_ngwee < 0 }">{{ signed(l.amount_ngwee) }}</span>
            <div class="row">
              <button v-if="l.status !== 'matched'" class="btn-quiet btn-small" @click="open(l)">{{ working.id === l.id ? 'Close' : 'Match' }}</button>
              <button v-else-if="!l.locked" class="btn-quiet btn-small" :disabled="busy" @click="unmatch(l)">Unmatch</button>
            </div>

            <div v-if="working.id === l.id && workingLine" class="work">
              <h4>Entries in the books</h4>
              <p class="muted small">Tick the entries this line is. Together they have to come to {{ signed(l.amount_ngwee - l.matched_ngwee) }} exactly.</p>
              <div v-if="!candidates.length" class="empty">Nothing open in the books for this account.</div>
              <ul class="picks">
                <li v-for="c in candidates.slice(0, 40)" :key="c.journal_line_id">
                  <label>
                    <input v-model="working.picks" type="checkbox" :value="c.journal_line_id" />
                    <span>{{ day(c.entry_date) }} · {{ c.entry_number }} · {{ c.memo }}</span>
                    <span class="amount" :class="{ out: c.remaining_ngwee < 0 }">{{ signed(c.remaining_ngwee) }}</span>
                  </label>
                </li>
              </ul>
              <div class="row">
                <span class="small" :class="{ good: picked === l.amount_ngwee - l.matched_ngwee }">Ticked: {{ signed(picked) }}</span>
                <button class="btn-primary btn-small" :disabled="busy || !working.picks.length" @click="match">Match</button>
              </div>

              <h4>Or record what only the bank knew</h4>
              <div class="form">
                <label class="field">What it is
                  <select v-model="working.kind">
                    <option value="" disabled>Choose</option>
                    <option v-if="l.amount_ngwee < 0" value="charge">Bank charge</option>
                    <option value="transfer">Transfer to or from another account</option>
                    <option value="other">Something else (interest, a refund from a supplier ...)</option>
                  </select>
                </label>
                <label v-if="working.kind === 'transfer'" class="field">Other account
                  <select v-model="working.account_code">
                    <option value="" disabled>Choose</option>
                    <option v-for="b in otherMoney" :key="b.code" :value="b.code">{{ b.code }} {{ b.name }}</option>
                  </select>
                </label>
                <label v-if="working.kind === 'other'" class="field">Account in the books
                  <select v-model="working.account_code">
                    <option value="" disabled>Choose</option>
                    <option v-for="b in incomeOrCost" :key="b.code" :value="b.code">{{ b.code }} {{ b.name }}</option>
                  </select>
                </label>
                <label class="field">Note<input v-model="working.memo" type="text" maxlength="120" :placeholder="l.description" /></label>
                <div class="actions">
                  <button class="btn-primary btn-small" :disabled="busy || !working.kind || (working.kind !== 'charge' && !working.account_code)" @click="recordLine">Record and match</button>
                </div>
              </div>
              <p v-if="working.kind === 'charge'" class="muted small">Goes to {{ bookName('6600') }}.</p>
            </div>
          </li>
        </ul>
      </section>

      <section class="card">
        <h3>Reconcile</h3>
        <p class="muted small">
          Enter the closing balance the statement shows on a date. The difference should be nothing once every line
          up to then is matched; lines still clearing are shown separately, not as a difference.
        </p>
        <div class="form">
          <label class="field">Statement date<input v-model="prep.statement_date" type="date" /></label>
          <label class="field">Closing balance (K)<input v-model="prep.balance" type="text" inputmode="decimal" placeholder="2650.00" /></label>
          <label class="field wide">Note<input v-model="prep.note" type="text" maxlength="400" /></label>
          <div class="actions"><button class="btn-primary" :disabled="busy || !prep.balance.trim()" @click="prepare">Prepare</button></div>
        </div>

        <div v-if="!recons.length" class="empty">No reconciliations yet.</div>
        <ul class="rows">
          <li v-for="r in recons" :key="r.id">
            <div class="what">
              <span><b>{{ day(r.statement_date) }}</b> · statement {{ signed(r.statement_balance_ngwee) }} · books {{ signed(r.ledger_balance_ngwee) }}</span>
              <span class="muted small">
                On the statement, not in the books: {{ signed(r.unmatched_statement_ngwee) }} ·
                in the books, not on the statement: {{ signed(r.unmatched_ledger_ngwee) }}
              </span>
              <span :class="r.difference_ngwee ? 'bad' : 'good'" class="small">
                {{ r.difference_ngwee ? `Unexplained difference ${signed(r.difference_ngwee)}` : 'Everything is explained' }}
              </span>
              <span class="muted small">
                Prepared by {{ r.prepared_by }}<template v-if="r.approved_by"> · approved by {{ r.approved_by }}</template>
                <template v-if="r.note"> · “{{ r.note }}”</template>
              </span>
            </div>
            <span class="pill" :class="{ neutral: r.status !== 'approved' }">{{ STATUS[r.status] ?? r.status }}</span>
            <div v-if="r.status === 'prepared' && canApprove" class="row">
              <template v-if="r.can_approve">
                <template v-if="r.difference_ngwee">
                  <template v-if="isOwner">
                    <input v-model="approving.note" type="text" maxlength="400" placeholder="Why the difference is accepted" @focus="approving.id = r.id" />
                    <button class="btn-primary btn-small" :disabled="busy || approving.id !== r.id || approving.note.trim().length < 10" @click="approve(r)">Approve with the difference</button>
                  </template>
                  <span v-else class="muted small">A difference needs an owner to approve it</span>
                </template>
                <button v-else class="btn-primary btn-small" :disabled="busy" @click="approve(r)">Approve</button>
              </template>
              <span v-else class="muted small">Someone other than {{ r.prepared_by }} approves it</span>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </AppShell>
</template>

<style scoped>
.card { margin-bottom: 1.1rem; }
.card h3 { margin: 0 0 .6rem; }
.card h4 { margin: 1rem 0 .4rem; font-size: .95rem; }
.top, .head { display: flex; flex-wrap: wrap; gap: .8rem 1.2rem; align-items: flex-end; justify-content: space-between; }
.facts { display: flex; flex-wrap: wrap; gap: .3rem 1rem; flex: 1 1 260px; }
.form { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: .7rem; margin: .8rem 0; align-items: end; }
.form .wide { grid-column: 1 / -1; }
.actions { display: flex; align-items: flex-end; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; }
.rows { list-style: none; margin: .6rem 0 0; padding: 0; display: grid; gap: .7rem; }
.rows > li { display: flex; flex-wrap: wrap; gap: .4rem 1rem; align-items: center; border-top: 1px solid var(--line); padding-top: .7rem; }
.rows > li:first-child { border-top: 0; padding-top: 0; }
.what { display: grid; gap: .15rem; min-width: 0; flex: 1 1 280px; overflow-wrap: anywhere; }
.amount { font-variant-numeric: tabular-nums; font-weight: 700; white-space: nowrap; }
.amount.out { color: var(--danger); }
.work { flex-basis: 100%; border: 1px solid var(--line); border-radius: 12px; padding: .8rem 1rem; }
.picks { list-style: none; margin: 0 0 .7rem; padding: 0; display: grid; gap: .3rem; max-height: 320px; overflow: auto; }
.picks label { display: flex; gap: .6rem; align-items: center; justify-content: space-between; font-size: .9rem; min-height: 36px; }
.picks label span:first-of-type { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.file { position: relative; overflow: hidden; cursor: pointer; display: inline-flex; align-items: center; }
.file input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
.toggle { display: inline-flex; gap: .35rem; align-items: center; }
.good { color: var(--green-deep); font-weight: 700; }
.bad { color: var(--danger); font-weight: 700; }
.small { font-size: .85rem; }
</style>
