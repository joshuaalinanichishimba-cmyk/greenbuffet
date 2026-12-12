<!--
  Spending and month end.

  Spending: whoever paid records it with the receipt. Small amounts go
  straight into the books; above the limit in Settings, someone else who may
  approve looks at it first, and nobody approves their own.

  Month end: once a month is finished and tidy, it is closed, and nothing can
  be written into it any more. Only an owner can reopen one, with a reason.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import SubNav from '../components/SubNav.vue'
import { ApiError, PendingApproval, api } from '../services/api'
import { fileUrl } from '../services/files'
import { kwacha, toNgwee } from '../services/money'
import { session } from '../stores/session'

interface Option { code: string; name: string; description?: string }
interface Setup { categories: Option[]; paid_from: Option[]; approval_over_ngwee: number }
interface Expense {
  id: string; number: string; spent_on: string; account_code: string; account_name: string
  paid_from: string; paid_from_name: string; payee: string; description: string; amount_ngwee: number
  reference: string; receipt_file_id: string | null; status: string; recorded_by: string; created_at: string
  decided_by: string | null; decided_at: string | null; decision_note: string; journal_number: string | null
  voided_by: string | null; void_reason: string; can_decide: boolean
}
interface Period {
  month: string; label: string; is_closed: boolean; can_close: boolean; blockers: string[]
  closed_by: string | null; closed_at: string | null; reopened_by: string | null; reopen_reason: string
  income_ngwee: number; costs_ngwee: number
}

const route = useRoute()
const tab = computed(() => (route.path.endsWith('/month-end') ? 'month' : 'spending'))
const canRecord = computed(() => session.can('expenses.record'))
const canApprove = computed(() => session.can('expenses.approve'))
const canClose = computed(() => session.can('periods.close'))
const isOwner = computed(() => session.user.value?.role_id === 'owner')

const setup = ref<Setup | null>(null)
const items = ref<Expense[]>([])
const periods = ref<Period[]>([])
const error = ref('')

// An action that needs both owners comes back as a request waiting for
// them (Owner approvals), shown as a notice, not an error.
const pending = ref('')
function report(e: unknown, fallback: string) {
  if (e instanceof PendingApproval) {
    pending.value = `${e.message}${e.summary ? ` (${e.summary})` : ''} See Owner approvals.`
    error.value = ''
    return
  }
  error.value = e instanceof ApiError ? e.message : fallback
}
const note = ref('')
const busy = ref(false)
const show = ref<'all' | 'waiting' | 'posted' | 'rejected' | 'voided' | 'withdrawn'>('all')

const today = () => new Date(Date.now() + 2 * 3600_000).toISOString().slice(0, 10)
const form = reactive({
  spent_on: today(), account_code: '', paid_from: '1005', payee: '', description: '', amount: '', reference: '',
})
const newCategory = ref('')
const addingCategory = ref(false)
const receipt = ref<File | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)

const waiting = computed(() => items.value.filter((e) => e.status === 'waiting'))
const shown = computed(() => (show.value === 'all' ? items.value : items.value.filter((e) => e.status === show.value)))
const amountNgwee = computed(() => toNgwee(form.amount || '0') ?? 0)
const overLimit = computed(() => !!setup.value && amountNgwee.value > setup.value.approval_over_ngwee)
const monthTotal = computed(() => {
  const month = today().slice(0, 7)
  return items.value.filter((e) => e.status === 'posted' && e.spent_on.startsWith(month)).reduce((n, e) => n + e.amount_ngwee, 0)
})

const STATUS: Record<string, string> = { waiting: 'Waiting for approval', posted: 'In the books', rejected: 'Not approved', voided: 'Voided', withdrawn: 'Withdrawn' }

function fail(e: unknown, fallback: string) {
  report(e, fallback)
}

async function load() {
  error.value = ''
  try {
    if (tab.value === 'spending') {
      const [s, list] = await Promise.all([api.get<Setup>('/expenses/setup'), api.get<Expense[]>('/expenses')])
      setup.value = s
      items.value = list
    } else {
      periods.value = await api.get<Period[]>('/books/periods')
      tasks.value = await api.get<Task[]>('/books/accounting-tasks')
    }
  } catch (e) {
    fail(e, 'Could not load this page.')
  }
}

async function addCategory() {
  if (busy.value || !isOwner.value || newCategory.value.trim().length < 2) return
  error.value = ''
  busy.value = true
  try {
    const category = await api.post<Option>('/expenses/categories', { name: newCategory.value.trim() })
    await load()
    form.account_code = category.code
    newCategory.value = ''
    addingCategory.value = false
    note.value = 'Spending category saved.'
  } catch (e) {
    fail(e, 'Could not add the category.')
  } finally {
    busy.value = false
  }
}

// ---- correcting mistakes (1.42.0) ----
// Waiting spending can be edited or withdrawn by the person who recorded it
// (or an approver). Spending already in the books is corrected: voided and
// the right one recorded, in one step, with a reason.
const editing = reactive<{ id: string; mode: '' | 'edit' | 'correct'; number: string; reason: string; receipt: string | null }>(
  { id: '', mode: '', number: '', reason: '', receipt: null })
const me = computed(() => session.user.value?.name ?? '')
function mayEdit(e: Expense) { return e.status === 'waiting' && (e.recorded_by === me.value || canApprove.value) }
function startEdit(e: Expense, mode: 'edit' | 'correct') {
  Object.assign(form, { spent_on: e.spent_on, account_code: e.account_code, paid_from: e.paid_from, payee: e.payee,
    description: e.description.replace(/ \(corrects EXP-[^)]+\)$/, ''), amount: (e.amount_ngwee / 100).toFixed(2),
    reference: e.reference })
  Object.assign(editing, { id: e.id, mode, number: e.number, reason: '', receipt: e.receipt_file_id })
  note.value = ''
  error.value = ''
  window.scrollTo({ top: 0, behavior: 'smooth' })
}
function stopEdit() {
  Object.assign(editing, { id: '', mode: '', number: '', reason: '', receipt: null })
  Object.assign(form, { payee: '', description: '', amount: '', reference: '' })
}
async function withdraw(e: Expense) {
  if (busy.value || !window.confirm(`Withdraw ${e.number} (${kwacha(e.amount_ngwee)}, ${e.description})? It is not in the books yet, so nothing else changes. Its number stays used.`)) return
  busy.value = true
  try {
    await api.post(`/expenses/${e.id}/withdraw`, { reason: 'Withdrawn' })
    note.value = `${e.number} withdrawn.`
    await load()
  } catch (err) { fail(err, 'Could not withdraw it.') } finally { busy.value = false }
}

// ---- spending categories you added ----
interface Custom { code: string; name: string; is_active: boolean; used: number }
const custom = ref<Custom[]>([])
const renaming = reactive<{ code: string; name: string }>({ code: '', name: '' })
async function loadCustom() {
  if (!isOwner.value) return
  try { custom.value = await api.get<Custom[]>('/expenses/categories') } catch { custom.value = [] }
}
async function renameCategory() {
  if (busy.value || renaming.name.trim().length < 2) return
  busy.value = true
  try {
    await api.patch(`/expenses/categories/${renaming.code}`, { name: renaming.name.trim() })
    note.value = 'Category renamed.'
    renaming.code = ''
    await Promise.all([load(), loadCustom()])
  } catch (e) { fail(e, 'Could not rename it.') } finally { busy.value = false }
}
async function setCategoryActive(c: Custom, active: boolean) {
  if (busy.value) return
  busy.value = true
  try {
    await api.post(`/expenses/categories/${c.code}/active`, { is_active: active })
    note.value = active ? `${c.name} is offered again.` : `${c.name} archived: no longer offered, its history stays.`
    await Promise.all([load(), loadCustom()])
  } catch (e) { fail(e, 'Could not change it.') } finally { busy.value = false }
}
async function deleteCategory(c: Custom) {
  if (busy.value || !window.confirm(`Delete the category "${c.name}"? Nothing has been recorded against it. This cannot be undone.`)) return
  busy.value = true
  try {
    await api.del(`/expenses/categories/${c.code}`)
    note.value = `${c.name} deleted.`
    await Promise.all([load(), loadCustom()])
  } catch (e) { fail(e, 'Could not delete it.') } finally { busy.value = false }
}

async function record() {
  error.value = ''
  note.value = ''
  if (editing.mode === 'correct' && editing.reason.trim().length < 5) {
    error.value = 'Say what was wrong, so the books show why it was corrected.'
    return
  }
  if (!form.account_code || form.description.trim().length < 3) {
    error.value = 'Enter what the money was spent on and choose its accounting category.'
    return
  }
  if (amountNgwee.value <= 0) {
    error.value = 'Enter the amount.'
    return
  }
  busy.value = true
  try {
    let receiptId: string | null = editing.mode ? editing.receipt : null
    if (receipt.value) {
      const stored = await api.uploadFile(receipt.value, { kind: 'receipt', attached_to: 'expense', note: form.description })
      receiptId = (stored as { id: string }).id
    }
    const fields = {
      spent_on: form.spent_on, account_code: form.account_code, paid_from: form.paid_from, payee: form.payee,
      description: form.description, amount_ngwee: amountNgwee.value, reference: form.reference,
      receipt_file_id: receiptId,
    }
    const wasNumber = editing.number
    const mode = editing.mode
    const saved = mode === 'edit' ? await api.patch<Expense>(`/expenses/${editing.id}`, fields)
      : mode === 'correct' ? await api.post<Expense>(`/expenses/${editing.id}/correct`, { ...fields, reason: editing.reason })
      : await api.post<Expense>('/expenses', fields)
    if (mode) stopEdit()
    note.value = mode === 'edit' ? `${saved.number} updated. It still waits for approval.`
      : mode === 'correct' ? `${wasNumber} was voided and ${saved.number} recorded with the right details.`
      : saved.status === 'posted'
      ? `${saved.number} is in the books.`
      : `${saved.number} is over the ${kwacha(setup.value?.approval_over_ngwee ?? 0)} limit, so it waits for someone else to approve it.`
    Object.assign(form, { payee: '', description: '', amount: '', reference: '' })
    receipt.value = null
    if (fileInput.value) fileInput.value.value = ''
    await load()
  } catch (e) {
    fail(e, 'Could not record it.')
  } finally {
    busy.value = false
  }
}

const deciding = reactive<{ id: string; action: 'approve' | 'reject' | 'void' | ''; text: string }>({ id: '', action: '', text: '' })

function startDecision(e: Expense, action: 'approve' | 'reject' | 'void') {
  Object.assign(deciding, { id: e.id, action, text: '' })
}

async function decide() {
  error.value = ''
  busy.value = true
  try {
    const path = `/expenses/${deciding.id}/${deciding.action}`
    await api.post(path, deciding.action === 'void' ? { reason: deciding.text } : { note: deciding.text })
    Object.assign(deciding, { id: '', action: '', text: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not save that.')
  } finally {
    busy.value = false
  }
}

async function openReceipt(e: Expense) {
  if (!e.receipt_file_id) return
  try {
    window.open(await fileUrl(e.receipt_file_id), '_blank', 'noopener')
  } catch {
    error.value = 'That receipt could not be opened.'
  }
}

// ---- accounting to put right ----
// A sale, refund or delivery whose journal entry could not be written. The
// record itself is safe; retrying posts it once the cause is fixed (a month
// reopened, an account restored), and never twice.
interface Task {
  id: string; created_at: string; kind: string; label: string; reference: string; entry_day: string
  error: string; status: string; attempts: number; last_attempt_at: string | null
}
const tasks = ref<Task[]>([])
const canFix = computed(() => session.canAny('journal.approve', 'periods.close'))
const resolving = reactive({ id: '', note: '' })

async function retryTask(t?: Task) {
  error.value = ''
  busy.value = true
  try {
    if (t) {
      const r = await api.post<Task>(`/books/accounting-tasks/${t.id}/retry`)
      note.value = r.status === 'resolved' ? `${t.label} ${t.reference} is now in the books.` : `Still not posted: ${r.error}`
    } else {
      const r = await api.post<{ posted: number; still_open: number }>('/books/accounting-tasks/retry-all')
      note.value = `${r.posted} posted${r.still_open ? `; ${r.still_open} still need attention` : ''}.`
    }
    await load()
  } catch (e) {
    fail(e, 'Could not retry.')
  } finally {
    busy.value = false
  }
}

async function resolveTask() {
  error.value = ''
  busy.value = true
  try {
    await api.post(`/books/accounting-tasks/${resolving.id}/resolve`, { note: resolving.note })
    Object.assign(resolving, { id: '', note: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not save that.')
  } finally {
    busy.value = false
  }
}

// ---- month end ----
const reopening = reactive({ month: '', reason: '' })

async function closeMonth(p: Period) {
  error.value = ''
  busy.value = true
  try {
    await api.post(`/books/periods/${p.month}/close`)
    note.value = `${p.label} is closed. Nothing can be posted into it now.`
    await load()
  } catch (e) {
    fail(e, 'Could not close the month.')
  } finally {
    busy.value = false
  }
}

async function reopenMonth() {
  error.value = ''
  busy.value = true
  try {
    await api.post(`/books/periods/${reopening.month}/reopen`, { reason: reopening.reason })
    note.value = 'The month is open again. The reason is kept in the activity log.'
    Object.assign(reopening, { month: '', reason: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not reopen the month.')
  } finally {
    busy.value = false
  }
}

const date = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''

watch(tab, load)
onMounted(() => { void load(); void loadCustom() })
</script>

<template>
  <AppShell>
    <PageHead
      :title="tab === 'spending' ? 'Spending' : 'Month end'"
      :lead="tab === 'spending'
        ? 'Rent, gas, repairs, cleaning: money going out that is not stock or pay. Keep the receipt with each one.'
        : 'Close a month once it is finished, so nothing can change in it afterwards.'"
    />
    <SubNav :links="[
      { to: '/expenses', label: 'Spending', show: canRecord || canApprove || session.can('books.view') },
      { to: '/expenses/month-end', label: 'Month end', show: canClose || session.can('books.view') },
    ]" />

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="pending" class="notice">{{ pending }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <template v-if="tab === 'spending'">
      <section v-if="waiting.length" class="card waiting">
        <h3>Waiting for approval</h3>
        <ul class="rows">
          <li v-for="e in waiting" :key="e.id">
            <div class="what">
              <span><b>{{ kwacha(e.amount_ngwee) }}</b> · {{ e.account_name }} · {{ e.description }}</span>
              <span class="muted">{{ e.payee }} · {{ e.spent_on }} · recorded by {{ e.recorded_by }}</span>
            </div>
            <div class="row">
              <button v-if="e.receipt_file_id" class="btn-quiet btn-small" @click="openReceipt(e)">Receipt</button>
              <template v-if="e.can_decide">
                <button class="btn-primary btn-small" @click="startDecision(e, 'approve')">Approve</button>
                <button class="btn-quiet btn-small" @click="startDecision(e, 'reject')">Turn down</button>
              </template>
              <span v-else class="muted small">{{ canApprove ? 'Yours: someone else approves it' : 'An approver decides' }}</span>
              <button v-if="mayEdit(e)" class="btn-quiet btn-small" :disabled="busy" @click="startEdit(e, 'edit')">Edit</button>
              <button v-if="mayEdit(e)" class="btn-quiet btn-small" :disabled="busy" @click="withdraw(e)">Withdraw</button>
            </div>
            <div v-if="deciding.id === e.id && deciding.action !== 'void'" class="decide">
              <label class="field grow">
                {{ deciding.action === 'approve' ? 'Note (optional)' : 'Why it is turned down' }}
                <input v-model="deciding.text" type="text" maxlength="200" />
              </label>
              <button class="btn-primary btn-small" :disabled="busy" @click="decide">{{ deciding.action === 'approve' ? 'Approve' : 'Turn down' }}</button>
              <button class="btn-quiet btn-small" @click="deciding.id = ''">Cancel</button>
            </div>
          </li>
        </ul>
      </section>

      <section v-if="canRecord && setup" class="card add">
        <h3>{{ editing.mode === 'edit' ? `Edit ${editing.number}` : editing.mode === 'correct' ? `Correct ${editing.number}` : 'Record spending' }}</h3>
        <p v-if="editing.mode === 'correct'" class="notice">
          {{ editing.number }} is already in the books. Saving voids it (a mirror entry dated today) and records the
          right one. Nothing is deleted.
        </p>
        <div class="form">
          <label class="field">Date<input v-model="form.spent_on" type="date" :max="today()" /></label>
          <label class="field">
            Accounting category
            <select v-model="form.account_code">
              <option value="" disabled>Choose…</option>
              <option v-for="c in setup.categories" :key="c.code" :value="c.code">{{ c.name }}</option>
            </select>
          </label>
          <label class="field">
            Paid from
            <select v-model="form.paid_from">
              <option v-for="p in setup.paid_from" :key="p.code" :value="p.code">{{ p.name }}</option>
            </select>
          </label>
          <label class="field">Amount (K)<input v-model="form.amount" type="text" inputmode="decimal" placeholder="0.00" /></label>
          <label class="field grow">What did you spend on?<input v-model="form.description" type="text" maxlength="200" placeholder="Type any business expense, e.g. generator servicing" /></label>
          <div v-if="isOwner && session.can('accounts.manage')" class="field grow">
            <button v-if="!addingCategory" type="button" class="btn-quiet btn-small" @click="addingCategory = true">+ Add your own category</button>
            <form v-else class="category-form" @submit.prevent="addCategory">
              <label class="field">New category name<input v-model="newCategory" type="text" minlength="2" maxlength="80" required placeholder="e.g. Transport and delivery" /></label>
              <div class="row"><button class="btn-primary btn-small" :disabled="busy || newCategory.trim().length < 2">Add category</button>
              <button type="button" class="btn-quiet btn-small" :disabled="busy" @click="addingCategory = false; newCategory = ''">Cancel</button></div>
            </form>
          </div>
          <label class="field">Paid to<input v-model="form.payee" type="text" maxlength="80" placeholder="Shop or person" /></label>
          <label class="field">Receipt number<input v-model="form.reference" type="text" maxlength="40" /></label>
          <label class="field">
            Receipt photo or PDF (gallery, camera or files)
            <input ref="fileInput" type="file" accept="image/*,application/pdf"
                   @change="receipt = ($event.target as HTMLInputElement).files?.[0] ?? null" />
          </label>
          <label v-if="editing.mode === 'correct'" class="field grow">What was wrong?
            <input v-model="editing.reason" type="text" maxlength="200" placeholder="e.g. Amount typed as K1,500 instead of K150" /></label>
          <div class="row">
            <button class="btn-primary" :disabled="busy || !form.account_code || form.description.trim().length < 3" @click="record">
              {{ editing.mode === 'edit' ? 'Save changes' : editing.mode === 'correct' ? 'Void and record the right one' : 'Record' }}</button>
            <button v-if="editing.mode" type="button" class="btn-quiet" :disabled="busy" @click="stopEdit">Cancel</button>
          </div>
        </div>
        <p class="muted small">
          Type any specific expense in the description. Select its accounting category, or add a new category if authorised. Up to {{ kwacha(setup.approval_over_ngwee) }} goes straight into the books.
          <b v-if="overLimit">This one is over that, so someone else approves it first.</b>
          Money from the till drawer is petty cash, recorded at the till instead.
        </p>
      </section>

      <details v-if="isOwner && custom.length" class="card categories">
        <summary><b>Spending categories you added</b> ({{ custom.length }})</summary>
        <ul class="rows">
          <li v-for="c in custom" :key="c.code">
            <div class="what">
              <template v-if="renaming.code === c.code">
                <input v-model="renaming.name" type="text" maxlength="80" aria-label="New name" @keyup.enter="renameCategory" />
              </template>
              <span v-else><b>{{ c.name }}</b> <span v-if="!c.is_active" class="pill neutral">Archived</span></span>
              <span class="muted small">{{ c.used ? `${c.used} record(s) use it` : 'Not used yet' }}</span>
            </div>
            <div class="row">
              <template v-if="renaming.code === c.code">
                <button class="btn-primary btn-small" :disabled="busy" @click="renameCategory">Save</button>
                <button class="btn-quiet btn-small" @click="renaming.code = ''">Cancel</button>
              </template>
              <template v-else>
                <button class="btn-quiet btn-small" :disabled="busy" @click="renaming.code = c.code; renaming.name = c.name">Rename</button>
                <button class="btn-quiet btn-small" :disabled="busy" @click="setCategoryActive(c, !c.is_active)">{{ c.is_active ? 'Archive' : 'Restore' }}</button>
                <button v-if="!c.used" class="btn-quiet btn-small danger" :disabled="busy" @click="deleteCategory(c)">Delete</button>
              </template>
            </div>
          </li>
        </ul>
      </details>

      <div class="list-bar">
        <span class="muted">This month in the books: <b>{{ kwacha(monthTotal) }}</b></span>
        <nav class="seg small-seg">
          <button v-for="s in (['all', 'waiting', 'posted', 'rejected', 'voided', 'withdrawn'] as const)" :key="s"
                  :aria-pressed="show === s" @click="show = s">{{ s === 'all' ? 'All' : STATUS[s] }}</button>
        </nav>
      </div>

      <div v-if="!shown.length" class="empty">Nothing recorded{{ show === 'all' ? ' yet' : ' with that status' }}.</div>
      <ul class="rows list">
        <li v-for="e in shown" :key="e.id" class="card">
          <div class="what">
            <span><b>{{ kwacha(e.amount_ngwee) }}</b> · {{ e.account_name }} · {{ e.description }}</span>
            <span class="muted">
              {{ e.number }} · {{ e.spent_on }} · {{ e.payee || 'no payee' }} · from {{ e.paid_from_name }}
              · recorded by {{ e.recorded_by }}
              <template v-if="e.decided_by"> · {{ e.status === 'rejected' ? 'turned down' : 'approved' }} by {{ e.decided_by }}</template>
              <template v-if="e.decision_note"> ({{ e.decision_note }})</template>
              <template v-if="e.voided_by"> · voided by {{ e.voided_by }}: {{ e.void_reason }}</template>
            </span>
          </div>
          <div class="row">
            <span class="pill" :class="{ neutral: e.status === 'rejected' || e.status === 'voided', warn: e.status === 'waiting' }">{{ STATUS[e.status] }}</span>
            <button v-if="e.receipt_file_id" class="btn-quiet btn-small" @click="openReceipt(e)">Receipt</button>
            <button v-if="canApprove && e.status === 'posted' && canRecord" class="btn-quiet btn-small" @click="startEdit(e, 'correct')">Correct</button>
            <button v-if="canApprove && e.status === 'posted'" class="btn-quiet btn-small" @click="startDecision(e, 'void')">Void</button>
          </div>
          <div v-if="deciding.id === e.id && deciding.action === 'void'" class="decide">
            <label class="field grow">Why it is voided<input v-model="deciding.text" type="text" maxlength="200" placeholder="Recorded twice" /></label>
            <button class="btn-primary btn-small" :disabled="busy || deciding.text.trim().length < 5" @click="decide">Void it</button>
            <button class="btn-quiet btn-small" @click="deciding.id = ''">Cancel</button>
          </div>
        </li>
      </ul>
    </template>

    <template v-else>
      <section v-if="tasks.length" class="card tasks">
        <div class="task-head">
          <h3>Accounting to put right</h3>
          <button v-if="canFix" class="btn-primary btn-small" :disabled="busy" @click="retryTask()">Retry all</button>
        </div>
        <p class="muted small">
          These were recorded (the money and stock are right) but their journal entries could not be written.
          Fix the cause, for example reopen the month, then retry. A retry never posts anything twice.
        </p>
        <ul class="rows">
          <li v-for="t in tasks" :key="t.id">
            <div class="what">
              <span><b>{{ t.label }}</b> · {{ t.reference }}<template v-if="t.entry_day"> · {{ t.entry_day }}</template></span>
              <span class="warn-text">{{ t.error }}</span>
              <span class="muted small">Noticed {{ date(t.created_at) }} · tried {{ t.attempts }} time{{ t.attempts === 1 ? '' : 's' }}</span>
            </div>
            <div v-if="canFix" class="row">
              <button class="btn-quiet btn-small" :disabled="busy" @click="retryTask(t)">Retry</button>
              <button class="btn-quiet btn-small" @click="Object.assign(resolving, { id: t.id, note: '' })">Put right by hand</button>
            </div>
            <div v-if="resolving.id === t.id" class="decide">
              <label class="field grow">How it was put right (kept in the activity log)
                <input v-model="resolving.note" type="text" maxlength="300" placeholder="Posted as a manual journal JE-..." />
              </label>
              <button class="btn-primary btn-small" :disabled="busy || resolving.note.trim().length < 10" @click="resolveTask">Save</button>
              <button class="btn-quiet btn-small" @click="resolving.id = ''">Cancel</button>
            </div>
          </li>
        </ul>
      </section>

      <p class="muted">
        Before closing: approve or remove draft journals, decide spending that is waiting, and close every till
        opened that month. After closing, anything the system records for that month by itself (a late offline sale,
        say) is dated today instead, and says so.
      </p>
      <ul class="rows list">
        <li v-for="p in periods" :key="p.month" class="card period">
          <div class="what">
            <b>{{ p.label }}</b>
            <span class="muted">Income {{ kwacha(p.income_ngwee) }} · costs {{ kwacha(p.costs_ngwee) }}</span>
            <span v-if="p.is_closed" class="muted">Closed by {{ p.closed_by }} on {{ date(p.closed_at) }}</span>
            <span v-else-if="p.reopened_by" class="muted">Reopened by {{ p.reopened_by }}: {{ p.reopen_reason }}</span>
            <ul v-if="!p.is_closed && p.blockers.length" class="blockers">
              <li v-for="b in p.blockers" :key="b">{{ b }}</li>
            </ul>
          </div>
          <div class="row">
            <span class="pill" :class="{ neutral: !p.is_closed }">{{ p.is_closed ? 'Closed' : 'Open' }}</span>
            <button v-if="canClose && p.can_close" class="btn-primary btn-small" :disabled="busy" @click="closeMonth(p)">Close {{ p.label }}</button>
            <button v-if="isOwner && p.is_closed" class="btn-quiet btn-small" @click="reopening.month = p.month">Reopen</button>
          </div>
          <div v-if="reopening.month === p.month" class="decide">
            <label class="field grow">Why it is reopened (kept in the activity log)<input v-model="reopening.reason" type="text" maxlength="200" /></label>
            <button class="btn-primary btn-small" :disabled="busy || reopening.reason.trim().length < 10" @click="reopenMonth">Reopen</button>
            <button class="btn-quiet btn-small" @click="reopening.month = ''">Cancel</button>
          </div>
        </li>
      </ul>
    </template>
  </AppShell>
</template>

<style scoped>
.category-form { display: grid; gap: .5rem; }
.category-form .field { min-width: 0; }

.card h3 { margin: 0 0 .8rem; }
.add, .waiting { margin-bottom: 1.2rem; }
.waiting { border-left: 4px solid var(--warn); }
.form { display: flex; gap: .8rem; flex-wrap: wrap; align-items: flex-end; }
.form .field { flex: 0 1 170px; min-width: 0; }
.form .grow, .decide .grow { flex: 1 1 240px; }
.form input[type=file] { max-width: 100%; }
.small { font-size: .85rem; }
.rows { list-style: none; margin: 0; padding: 0; display: grid; gap: .7rem; }
.rows > li { display: flex; flex-wrap: wrap; gap: .6rem 1rem; align-items: center; justify-content: space-between; }
.waiting .rows > li { border-top: 1px solid var(--line); padding-top: .7rem; }
.what { display: grid; gap: .15rem; min-width: 0; flex: 1 1 320px; overflow-wrap: anywhere; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; }
.decide { flex-basis: 100%; display: flex; gap: .6rem; flex-wrap: wrap; align-items: flex-end; }
.list-bar { display: flex; justify-content: space-between; align-items: center; gap: .8rem; flex-wrap: wrap; margin: 0 0 .8rem; }
.small-seg button { padding: .35rem .8rem; font-size: .85rem; }
.blockers { margin: .3rem 0 0; padding-left: 1.1rem; color: var(--warn); font-size: .9rem; }
.tasks { border-left: 4px solid var(--warn); margin-bottom: 1.2rem; }
.task-head { display: flex; justify-content: space-between; align-items: center; gap: .8rem; flex-wrap: wrap; }
.task-head h3 { margin: 0; }
.warn-text { color: var(--warn); font-size: .9rem; }
</style>
