<!--
  Team → Sign-in and devices (1.40.0).

  For owners, managers and IT. Shows how each person signs in (never a
  password or PIN: nobody can see those), who asked for help, which tills
  accept staff PINs, and the sign-in rules. What each person can do here is
  decided by the server: managers reset cashier and kitchen accounts only,
  owners change the rules, offline.manage changes the tills.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import Icon from '../components/Icon.vue'
import { ApiError, api } from '../services/api'
import { session } from '../stores/session'

interface Person {
  id: string; name: string; role_id: string; role: string; active: boolean; email: string; email_verified: boolean
  username: string; employee_no: string; pin_allowed: boolean; pin_set: boolean; pin_locked: boolean
  pin_blocked: boolean; passkeys: number; passkey_allowed: boolean; privileged: boolean
  access_code_until: string | null; last_login_at: string | null; may_reset: boolean
}
interface RoleRule { id: string; label: string; privileged: boolean; pin: boolean; passkey: boolean; email_required: boolean }
interface Overview {
  policy: { pin_roles: string[]; passkey_roles: string[] | '*'; pin_failures: number; pin_failures_range: number[];
    lock_minute_choices: number[]; roles: RoleRule[] }
  lock_minutes: number
  people: Person[]
  requests: { id: string; at: string; what: string; typed: string; user_id: string; name: string }[]
  tills: { id: string; name: string; status: string; quick_login: boolean; staff_list: boolean; assigned: string[];
    last_seen_at: string | null }[]
  may: { policy: boolean; tills: boolean; reset: boolean }
}

const data = ref<Overview | null>(null)
const error = ref('')
const note = ref('')
const busy = ref('')
const filter = ref('')
const issued = ref<{ name: string; account: string; code: string; until: string } | null>(null)

async function load() {
  error.value = ''
  try {
    data.value = await api.get<Overview>('/staff-auth/overview')
    Object.assign(rules, {
      pin_roles: [...data.value.policy.pin_roles],
      passkey_all: data.value.policy.passkey_roles === '*',
      passkey_roles: data.value.policy.passkey_roles === '*' ? data.value.policy.roles.map((r) => r.id)
        : [...data.value.policy.passkey_roles],
      pin_failures: data.value.policy.pin_failures,
      lock_minutes: data.value.policy.lock_minute_choices.includes(data.value.lock_minutes) ? data.value.lock_minutes : 5,
    })
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the sign-in overview.'
  }
}
onMounted(load)

// A restaurant has a few dozen people; the page still stays quick with
// thousands by drawing at most SHOW rows and finding the rest by search.
const SHOW = 100
const matching = computed(() => {
  const q = filter.value.trim().toLowerCase()
  return (data.value?.people ?? []).filter((p) => !q || [p.name, p.role, p.username, p.employee_no, p.email]
    .some((v) => (v || '').toLowerCase().includes(q)))
})
const people = computed(() => matching.value.slice(0, SHOW))
const assignFilter = ref('')
const pinPeople = computed(() => {
  const q = assignFilter.value.trim().toLowerCase()
  return (data.value?.people ?? []).filter((p) => p.active && p.pin_allowed && (!q || p.name.toLowerCase().includes(q)))
    .slice(0, SHOW)
})
const fail = (e: unknown, fallback: string) => { error.value = e instanceof ApiError ? e.message : fallback }
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '—')
const signsInAs = (p: Person) => p.username ? `@${p.username}` : p.employee_no || p.email || '—'

function pinState(p: Person): string {
  if (!p.pin_allowed) return p.privileged ? 'Not for this role' : 'Not allowed'
  if (!p.pin_set) return 'Not set'
  if (p.pin_blocked) return 'Switched off'
  if (p.pin_locked) return 'Locked for now'
  return 'Set'
}

function identity(name: string): string | null {
  const answer = window.prompt(`How did you check that this is really ${name}? (for example: "in person, at the counter")`)
  if (!answer || answer.trim().length < 3) return null
  return answer.trim()
}

async function giveCode(p: { id: string; name: string }) {
  const check = identity(p.name)
  if (!check) return
  busy.value = p.id
  error.value = ''
  try {
    const r = await api.post<{ code: string; until: string; account: string; name: string }>(
      `/staff-auth/people/${p.id}/access-code`, { identity_check: check })
    issued.value = { name: r.name, account: r.account, code: r.code, until: r.until }
    await load()
  } catch (e) {
    fail(e, 'Could not make an access code.')
  } finally {
    busy.value = ''
  }
}

// Why someone cannot activate (1.47.0): only what the records show.
interface Diagnosis {
  name: string; role: string; status: string; username: string; sign_in_staff_no: string; staff_record_no: string
  email: string; advice: string; account_wrong_tries_recent: number
  code: { state: string; issued_at: string | null; expires_at: string | null; wrong_tries: number; issued_by: string; earlier_codes: number }
  latest_failure: { at: string; detail: string } | null
  conflicts: { identifier: string; value: string; also: string[] }[]
}
const diagnosis = ref<Diagnosis | null>(null)
async function diagnose(p: { id: string }) {
  busy.value = p.id
  try { diagnosis.value = await api.get<Diagnosis>(`/staff-auth/people/${p.id}/activation`) } catch (e) {
    fail(e, 'Could not check this account.')
  } finally { busy.value = '' }
}

async function resetPin(p: { id: string; name: string }) {
  const check = identity(p.name)
  if (!check) return
  busy.value = p.id
  try {
    await api.post(`/staff-auth/people/${p.id}/pin/reset`, { identity_check: check })
    note.value = `${p.name}'s PIN was cleared. They sign in with their password and choose a new one.`
    await load()
  } catch (e) {
    fail(e, 'Could not reset the PIN.')
  } finally {
    busy.value = ''
  }
}

async function removePasskeys(p: Person) {
  const reason = window.prompt(`Why remove ${p.name}'s passkeys? (for example: "phone lost")`)
  if (!reason || reason.trim().length < 3) return
  busy.value = p.id
  try {
    await api.post(`/staff-auth/people/${p.id}/passkeys/remove`, { reason: reason.trim() })
    note.value = `${p.name}'s passkeys were removed.`
    await load()
  } catch (e) {
    fail(e, 'Could not remove the passkeys.')
  } finally {
    busy.value = ''
  }
}

async function closeRequest(id: string) {
  try {
    await api.post(`/staff-auth/requests/${id}/close`, {})
    await load()
  } catch (e) {
    fail(e, 'Could not close the request.')
  }
}

async function saveTill(t: Overview['tills'][number]) {
  busy.value = t.id
  try {
    await api.put(`/staff-auth/tills/${t.id}`, { quick_login: t.quick_login, staff_list: t.staff_list, assigned: t.assigned })
    note.value = `${t.name} saved.`
    await load()
  } catch (e) {
    fail(e, 'Could not save the till.')
    await load()
  } finally {
    busy.value = ''
  }
}

// ---- add staff without email (managers and owners) --------------------------------------
const add = reactive({ name: '', username: '', employee_no: '', email: '', role_id: 'cashier', saving: false })
const addRoles = computed(() => (data.value?.policy.roles ?? [])
  .filter((r) => session.can('staff.manage') ? r.id !== 'owner' || session.can('staff.manage') : !r.privileged))
const addRole = computed(() => data.value?.policy.roles.find((r) => r.id === add.role_id))
async function addPerson() {
  error.value = ''
  add.saving = true
  try {
    const created = await api.createUser({ name: add.name.trim(), role_id: add.role_id, email: add.email.trim() || null,
      username: add.username.trim() || null, employee_no: add.employee_no.trim() || null })
    if (created.access_code) {
      issued.value = { name: created.name, account: created.username || created.employee_no || '',
        code: created.access_code, until: created.access_code_until ?? '' }
    } else {
      note.value = `${created.name} was created with a temporary password: ${created.temporary_password}. Hand it over now; it is not shown again.`
    }
    Object.assign(add, { name: '', username: '', employee_no: '', email: '' })
    await load()
  } catch (e) {
    fail(e, 'Could not create the account.')
  } finally {
    add.saving = false
  }
}

// ---- the rules (owners) ----------------------------------------------------------------
const rules = reactive({ pin_roles: [] as string[], passkey_all: true, passkey_roles: [] as string[], pin_failures: 5,
  lock_minutes: 5, saving: false })
async function saveRules() {
  rules.saving = true
  error.value = ''
  try {
    await api.put('/staff-auth/policy', { pin_roles: rules.pin_roles, pin_failures: rules.pin_failures,
      passkey_roles: rules.passkey_all ? '*' : rules.passkey_roles, lock_minutes: rules.lock_minutes })
    note.value = 'Sign-in rules saved. The other owner has been told.'
    await load()
  } catch (e) {
    fail(e, 'Could not save the rules.')
  } finally {
    rules.saving = false
  }
}
function activationLink() {
  const i = issued.value
  if (!i || !i.account) return ''
  return 'https://pos.thegreenbuffet.com/activate#' + new URLSearchParams({ account: i.account, code: i.code, staff: '1' }).toString()
}
async function shareActivation() {
  const link = activationLink()
  if (!link || !issued.value) return
  const message = 'Green Buffet account setup for ' + issued.value.name + '. Open this private, single-use link to choose your password: ' + link
  if (navigator.share) {
    try { await navigator.share({ title: 'Green Buffet account setup', text: message }); return }
    catch (e) { if (e instanceof Error && e.name === 'AbortError') return }
  }
  await copy(link)
  note.value = 'Activation link copied. Send it privately to the verified employee only.'
}
async function copy(text: string) {
  try { await navigator.clipboard.writeText(text) } catch { /* on screen anyway */ }
}
</script>

<template>
  <AppShell>
    <h1>Sign-in and devices</h1>
    <p class="lead">How each person signs in, who needs help, and which tills accept staff PINs. Nobody can see
      anyone’s password or PIN here, or anywhere else.</p>

    <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
    <p v-if="note" class="alert info" role="status"><Icon name="check" :size="18" /><span>{{ note }}</span>
      <button class="btn-quiet btn-small" @click="note = ''">OK</button></p>

    <div v-if="issued" class="issued">
      <b>Access code for {{ issued.name }}</b>
      <code>{{ issued.code }}</code>
      <p class="muted">Give it to {{ issued.name.split(' ')[0] }} in person. On the sign-in page they choose
        <b>First time? Use your access code</b>, type <b>{{ issued.account }}</b> and this code, and choose their own
        password (and PIN). It works once, until {{ when(issued.until) }}. It is not shown again.</p>
      <div class="issued-actions">
        <button class="btn-quiet btn-small" @click="copy(issued.code)">Copy code</button>
        <button class="btn-quiet btn-small" @click="copy(activationLink())">Copy activation link</button>
        <button class="btn-quiet btn-small" @click="shareActivation()">Share activation link</button>
        <p class="muted">Send only to this verified employee. Anyone with the link can use the code. Do not share in a group.</p>
        <button class="btn-quiet btn-small" @click="issued = null">Done</button>
      </div>
    </div>

    <p v-if="!data && !error" class="muted">Loading…</p>
    <template v-if="data">
      <section v-if="data.requests.length" class="panel">
        <h2>Asked for help ({{ data.requests.length }})</h2>
        <ul class="requests">
          <li v-for="r in data.requests" :key="r.id">
            <span><b>{{ r.name || `“${r.typed}”` }}</b> forgot their {{ r.what }} · {{ when(r.at) }}
              <span v-if="!r.name" class="muted"> (no account matches what was typed)</span></span>
            <span class="actions">
              <template v-if="r.user_id && data.may.reset">
                <button v-if="r.what === 'pin'" class="btn-quiet btn-small" @click="resetPin({ id: r.user_id, name: r.name })">Reset PIN</button>
                <button class="btn-quiet btn-small" @click="giveCode({ id: r.user_id, name: r.name })">Give access code</button>
              </template>
              <button class="btn-quiet btn-small" @click="closeRequest(r.id)">Close</button>
            </span>
          </li>
        </ul>
        <p class="muted small">Check it is really them (in person, or by calling the number you have on file) before
          resetting anything.</p>
      </section>

      <section v-if="data.may.reset" class="panel">
        <h2>Add a member of staff</h2>
        <p class="muted small">Cashier and kitchen staff do not need an email address: give them a username or staff
          number, and they set their own password with a one-time code.</p>
        <div class="add-grid">
          <label class="field">Full name <input v-model="add.name" type="text" autocomplete="off" /></label>
          <label class="field">Role
            <select v-model="add.role_id">
              <option v-for="r in addRoles" :key="r.id" :value="r.id">{{ r.label }}</option>
            </select>
          </label>
          <label class="field">Username <input v-model="add.username" type="text" autocapitalize="off" spellcheck="false"
                                               placeholder="mary.banda" autocomplete="off" /></label>
          <label class="field">Staff number <span class="muted">(optional)</span>
            <input v-model="add.employee_no" type="text" placeholder="GB014" autocomplete="off" /></label>
          <label class="field">Email <span class="muted">{{ addRole?.email_required ? '(needed for this role)' : '(optional)' }}</span>
            <input v-model="add.email" type="email" autocomplete="off" /></label>
          <button class="btn-primary" :disabled="add.saving || add.name.trim().length < 3" @click="addPerson">
            {{ add.saving ? 'Creating…' : 'Create account' }}</button>
        </div>
      </section>

      <section class="panel">
        <div class="head-row">
          <h2>How each person signs in</h2>
          <input v-model="filter" type="search" placeholder="Find a person" aria-label="Find a person" />
        </div>
        <section v-if="diagnosis" class="card diag" aria-live="polite">
          <div class="card-head"><h3>{{ diagnosis.name }}: sign-in check</h3>
            <button class="btn-quiet btn-small" @click="diagnosis = null">Close</button></div>
          <p><b>What to do:</b> {{ diagnosis.advice }}</p>
          <ul class="small">
            <li>{{ diagnosis.role }} · account {{ diagnosis.status }} · email {{ diagnosis.email }}</li>
            <li>Signs in as: {{ [diagnosis.username && '@' + diagnosis.username, diagnosis.sign_in_staff_no, diagnosis.staff_record_no && diagnosis.staff_record_no !== diagnosis.sign_in_staff_no ? diagnosis.staff_record_no + ' (staff record)' : ''].filter(Boolean).join(', ') || '—' }}</li>
            <li>Access code: <b>{{ diagnosis.code.state }}</b><template v-if="diagnosis.code.issued_at"> · given {{ when(diagnosis.code.issued_at) }} by {{ diagnosis.code.issued_by }}, until {{ when(diagnosis.code.expires_at) }} · {{ diagnosis.code.wrong_tries }} wrong tries</template><template v-if="diagnosis.code.earlier_codes"> · {{ diagnosis.code.earlier_codes }} earlier code(s), now cancelled</template></li>
            <li v-if="diagnosis.latest_failure">Last refusal {{ when(diagnosis.latest_failure.at) }}: {{ diagnosis.latest_failure.detail }}</li>
            <li v-for="c in diagnosis.conflicts" :key="c.value">Their {{ c.identifier }} {{ c.value }} also matches {{ c.also.join(', ') }}: the code decides which account, but the username is clearest.</li>
          </ul>
        </section>
        <p v-if="matching.length > people.length" class="muted small">Showing {{ people.length }} of
          {{ matching.length }}. Search to find someone else.</p>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Signs in as</th><th>Email</th><th>Staff PIN</th><th>Passkeys</th><th>Last sign-in</th><th></th></tr></thead>
            <tbody>
              <tr v-for="p in people" :key="p.id" :class="{ off: !p.active }">
                <td><b>{{ p.name }}</b><br><span class="muted small">{{ p.role }}{{ p.active ? '' : ' · switched off' }}</span></td>
                <td>{{ signsInAs(p) }}</td>
                <td>{{ p.email || 'none' }}<span v-if="p.email && !p.email_verified" class="muted small"> · not confirmed</span></td>
                <td><span class="tag" :class="{ warn: p.pin_locked || p.pin_blocked }">{{ pinState(p) }}</span></td>
                <td>{{ p.passkey_allowed ? p.passkeys : '—' }}</td>
                <td class="small">{{ when(p.last_login_at) }}<br>
                  <span v-if="p.access_code_until" class="muted">code open until {{ when(p.access_code_until) }}</span></td>
                <td class="actions">
                  <template v-if="p.may_reset && p.active && p.id !== session.user.value?.id">
                    <button class="btn-quiet btn-small" :disabled="busy === p.id" @click="giveCode(p)">Access code</button>
                    <button class="btn-quiet btn-small" :disabled="busy === p.id" @click="diagnose(p)">Why can't they sign in?</button>
                    <button v-if="p.pin_set" class="btn-quiet btn-small" :disabled="busy === p.id" @click="resetPin(p)">Reset PIN</button>
                    <button v-if="p.passkeys" class="btn-quiet btn-small" :disabled="busy === p.id" @click="removePasskeys(p)">Remove passkeys</button>
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <h2>Tills for staff PIN sign-in</h2>
        <p class="muted small">A device must first be registered and approved under
          <RouterLink to="/devices">Offline devices</RouterLink>. Switch PIN sign-in on only for the restaurant’s own
          tills. A PIN never works anywhere else.</p>
        <p v-if="!data.tills.length" class="muted">No devices are registered yet.</p>
        <div v-for="t in data.tills" :key="t.id" class="till">
          <div class="till-head"><b>{{ t.name }}</b>
            <span class="tag" :class="{ warn: t.status !== 'approved' }">{{ t.status === 'approved' ? 'Approved' : 'Waiting for approval' }}</span>
            <span class="muted small">last seen {{ when(t.last_seen_at) }}</span></div>
          <fieldset :disabled="!data.may.tills || t.status !== 'approved' || busy === t.id">
            <label class="check"><input v-model="t.quick_login" type="checkbox" /> Staff may sign in here with their PIN</label>
            <label class="check"><input v-model="t.staff_list" type="checkbox" :disabled="!t.quick_login" />
              Show the staff to pick from (names only)</label>
            <details class="assign">
              <summary>Who may use a PIN on this till: {{ t.assigned.length ? `${t.assigned.length} named people` : 'every cashier and kitchen account' }}</summary>
              <input v-model="assignFilter" type="search" placeholder="Find a person" aria-label="Find a person to allow" />
              <label v-for="p in pinPeople" :key="p.id" class="check">
                <input v-model="t.assigned" type="checkbox" :value="p.id" /> {{ p.name }} <span class="muted">· {{ p.role }}</span>
              </label>
            </details>
            <button v-if="data.may.tills" class="btn-primary btn-small" @click="saveTill(t)">Save {{ t.name }}</button>
          </fieldset>
        </div>
      </section>

      <section class="panel">
        <h2>Sign-in rules</h2>
        <p class="muted small">A password always works, for everyone. Roles that approve money, change settings or see
          private records ({{ data.policy.roles.filter((r) => r.privileged).map((r) => r.label).join(', ') }}) always
          need an email address and never use a PIN; this cannot be switched off here.</p>
        <fieldset :disabled="!data.may.policy || rules.saving">
          <p class="rule-title">Staff PIN on approved tills</p>
          <label v-for="r in data.policy.roles" :key="r.id" class="check">
            <input v-model="rules.pin_roles" type="checkbox" :value="r.id" :disabled="r.privileged" /> {{ r.label }}
            <span v-if="r.privileged" class="muted small">· never</span>
          </label>
          <p class="rule-title">Passkeys (fingerprint, face or device PIN)</p>
          <label class="check"><input v-model="rules.passkey_all" type="checkbox" /> Every role</label>
          <template v-if="!rules.passkey_all">
            <label v-for="r in data.policy.roles" :key="r.id" class="check">
              <input v-model="rules.passkey_roles" type="checkbox" :value="r.id" /> {{ r.label }}</label>
          </template>
          <div class="rule-row">
            <label class="field">Wrong PINs before the PIN locks
              <input v-model.number="rules.pin_failures" type="number" :min="data.policy.pin_failures_range[0]"
                     :max="data.policy.pin_failures_range[1]" /></label>
            <label class="field">Lock an idle screen after
              <select v-model.number="rules.lock_minutes">
                <option v-for="m in data.policy.lock_minute_choices" :key="m" :value="m">{{ m }} minute{{ m === 1 ? '' : 's' }}</option>
              </select></label>
          </div>
          <p class="muted small">A locked PIN opens again after 15 minutes, then after an hour; locked a third time,
            it stays off until a manager resets it. Five minutes is a good screen lock for counter tills.</p>
          <button v-if="data.may.policy" class="btn-primary" @click="saveRules">{{ rules.saving ? 'Saving…' : 'Save rules' }}</button>
          <p v-else class="muted small">Only an owner can change these.</p>
        </fieldset>
      </section>
    </template>
  </AppShell>
</template>

<style scoped>
.panel { margin-bottom: 1rem; }
.head-row { display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; flex-wrap: wrap; }
.requests { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.5rem; }
.requests li { display: flex; justify-content: space-between; gap: 0.75rem; flex-wrap: wrap; align-items: center;
  padding: 0.5rem 0; border-bottom: 1px solid var(--line); }
.actions { display: flex; gap: 0.35rem; flex-wrap: wrap; }
.small { font-size: 0.85rem; }
.tag.warn { background: var(--warn-soft); color: var(--warn); }
tr.off td { opacity: 0.6; }
.till { border: 1px solid var(--line); border-radius: 12px; padding: 0.75rem; margin-top: 0.6rem; }
.till-head { display: flex; gap: 0.6rem; align-items: center; flex-wrap: wrap; margin-bottom: 0.4rem; }
fieldset { border: 0; padding: 0; margin: 0; display: grid; gap: 0.4rem; }
.check { display: flex; gap: 0.45rem; align-items: center; }
.assign summary { cursor: pointer; margin: 0.3rem 0; }
.rule-title { font-weight: 600; margin: 0.6rem 0 0.1rem; }
.rule-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0.75rem; }
.add-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0.6rem; align-items: end; }
.issued { border: 1px solid var(--green); border-radius: 12px; padding: 0.9rem; margin-bottom: 1rem; background: var(--leaf-soft); }
.issued code { display: block; font-size: 1.4rem; letter-spacing: 0.1em; margin: 0.4rem 0; }
.issued-actions { display: flex; gap: 0.4rem; }
</style>
