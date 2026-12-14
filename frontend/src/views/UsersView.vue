<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import SubNav from '../components/SubNav.vue'
import { ApiError, api, type Role, type User } from '../services/api'
import { session } from '../stores/session'

const users = ref<User[]>([])
const roles = ref<Role[]>([])
const loading = ref(true)
const error = ref('')
const busyId = ref('')

/** Shown once after a password or access code is issued; never retrievable afterwards. */
/** Roles invited by email with a one-time link: owners and the management roles (1.47.2). */
const INVITED = ['owner', 'manager', 'accountant', 'analyst', 'it']
const issued = ref<{ name: string; email: string; password: string; code?: boolean; account?: string; until?: string; invited?: boolean; reset?: boolean } | null>(null)

const form = reactive({ name: '', email: '', username: '', employee_no: '', role_id: '', saving: false })
const requiresEmail = (roleId: string) => ['owner', 'it', 'manager', 'accountant', 'analyst'].includes(roleId)
const emailHint = (roleId: string) => requiresEmail(roleId) ? '(required for email sign-in)' : '(optional unless two-step is required)'
const signsInAs = (u: User) => u.email || (u.username ? `@${u.username}` : '') || u.employee_no || '—'

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [u, r] = await Promise.all([api.users(), api.roles()])
    users.value = u
    roles.value = r
    if (!form.role_id) form.role_id = r.find((x) => x.id === 'cashier')?.id ?? r[0]?.id ?? ''
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load staff accounts.'
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function addUser() {
  error.value = ''
  if (form.name.trim().length < 3) {
    error.value = 'Enter the full name.'
    return
  }
  if (requiresEmail(form.role_id) && !form.email.trim()) {
    error.value = 'Enter the employee’s own email address for this role.'
    return
  }
  form.saving = true
  try {
    const created = await api.createUser({
      name: form.name.trim(), email: form.email.trim() || null, username: form.username.trim() || null,
      employee_no: form.employee_no.trim() || null, role_id: form.role_id,
    })
    issued.value = INVITED.includes(created.role_id) && !created.temporary_password && !created.access_code
      ? { name: created.name, email: created.email ?? '', password: '', invited: true }
      : created.access_code
      ? { name: created.name, email: '', password: created.access_code, code: true,
          account: created.username || created.employee_no || '', until: created.access_code_until ?? '' }
      : { name: created.name, email: created.email ?? '', password: created.temporary_password ?? '' }
    form.name = ''
    form.email = ''
    form.username = ''
    form.employee_no = ''
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not create the account.'
  } finally {
    form.saving = false
  }
}

// Changing someone's role (1.47.0): an in-page form, never a browser prompt.
// Management roles sign in with email, so the person's own address is asked
// for there; cancelling puts the list back exactly as it was saved.
const promote = reactive({ user: null as User | null, role_id: '', email: '', saving: false, error: '' })
const roleLabel = (id: string) => roles.value.find((r) => r.id === id)?.label ?? id
function changeRole(user: User, role_id: string, select?: HTMLSelectElement) {
  if (role_id === user.role_id) return
  if (select) select.value = user.role_id      // shown as saved until it is
  Object.assign(promote, { user, role_id, email: '', saving: false, error: '' })
}
async function confirmRole() {
  const u = promote.user
  if (!u) return
  const needsEmail = requiresEmail(promote.role_id) && !u.email
  if (needsEmail && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(promote.email.trim())) {
    promote.error = 'Enter the employee’s own email address. Do not use your own.'
    return
  }
  promote.saving = true
  promote.error = ''
  try {
    await patch(u, needsEmail ? { role_id: promote.role_id, email: promote.email.trim() } : { role_id: promote.role_id })
    if (error.value) {
      promote.error = error.value
      error.value = ''
      return
    }
    promote.user = null
  } catch (e) {
    promote.error = e instanceof Error ? e.message : 'Could not change the role.'
  } finally {
    promote.saving = false
  }
}

async function toggleActive(user: User) {
  await patch(user, { is_active: !user.is_active })
}

async function patch(user: User, changes: Partial<Pick<User, 'name' | 'email' | 'role_id' | 'is_active'>>) {
  error.value = ''
  busyId.value = user.id
  try {
    const updated = await api.patchUser(user.id, changes)
    users.value = users.value.map((u) => (u.id === updated.id ? updated : u))
    if (updated.id === session.user.value?.id) session.update(updated)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save that change.'
    await load()
  } finally {
    busyId.value = ''
  }
}

const notice = ref('')
async function resendInvite(user: User) {
  error.value = ''
  notice.value = ''
  busyId.value = user.id
  try {
    const r = await api.resendInvite(user.id)
    notice.value = `A new invitation went to ${r.sent_to}. The earlier link no longer works.`
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not send the invitation.'
  } finally {
    busyId.value = ''
  }
}

async function resetPassword(user: User) {
  error.value = ''
  busyId.value = user.id
  try {
    const result = await api.resetUserPassword(user.id)
    issued.value = result.temporary_password
      ? { name: result.user.name, email: result.user.email ?? '', password: result.temporary_password }
      : { name: result.user.name, email: result.sent_to ?? '', password: '', invited: true, reset: result.sent === 'reset link' }
    users.value = users.value.map((u) => (u.id === result.user.id ? result.user : u))
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not reset that password.'
  } finally {
    busyId.value = ''
  }
}

async function copyPassword() {
  if (!issued.value) return
  try {
    await navigator.clipboard.writeText(issued.value.password)
  } catch {
    /* clipboard blocked: the password is on screen to read anyway */
  }
}

function rename(user: User) {
  const next = window.prompt('Full name', user.name)
  if (next && next.trim() !== user.name) patch(user, { name: next.trim() })
}

function changeEmail(user: User) {
  const next = window.prompt('Email used to sign in', user.email ?? '')
  if (next && next.trim().toLowerCase() !== user.email) patch(user, { email: next.trim().toLowerCase() })
}
</script>

<template>
  <AppShell>
    <h1>Staff & roles</h1>
    <p class="lead">
      Everyone who signs in needs their own account, so the till, the kitchen and the books all
      record who did what. Owners, managers, accountants, business analysts and IT are invited by
      email and choose their own password from the link; cashier and kitchen accounts get a temporary
      password or access code. The email of someone who was removed can be used again.
    </p>
    <SubNav :links="[{ to: '/users', label: 'Staff', show: session.can('staff.manage') }, { to: '/roles', label: 'Roles & permissions', show: session.can('roles.manage') }]" />

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="alert" role="status">{{ notice }}</p>

    <div v-if="issued" class="issued">
      <b>{{ issued.reset ? 'Reset link emailed' : issued.invited ? 'Invitation sent' : issued.code ? 'Access code' : 'Temporary password' }} for {{ issued.name }}</b>
      <code v-if="!issued.invited">{{ issued.password }}</code>
      <p v-if="issued.reset" class="muted">
        A one-time link went to {{ issued.email }}. {{ issued.name.split(' ')[0] }} opens it and chooses a new password;
        their old password and devices are already switched off. Nobody ever sees their password.
      </p>
      <p v-else-if="issued.invited" class="muted">
        An invitation went to {{ issued.email }}. {{ issued.name.split(' ')[0] }} opens the link (it works once, for
        24 hours) and chooses their own password; signing in then also asks for a code sent to that address. The
        owners are told when they activate it. Nobody ever sees their password.
      </p>
      <p v-else-if="issued.code" class="muted">
        Give this to {{ issued.name.split(' ')[0] }} in person. On the sign-in page they choose
        <b>First time? Use your access code</b>, type <b>{{ issued.account }}</b> and this code, then choose their own
        password (and PIN). It works once, until {{ issued.until ? new Date(issued.until).toLocaleString() : 'tomorrow' }}.
        Nobody, you included, ever sees the password they choose.
      </p>
      <p v-else class="muted">
        Hand this to them now. They sign in with {{ issued.email || 'their username or staff number' }} and this
        temporary password (capitals matter), or type both under <b>First time? Use your access code</b>, then choose
        their own password. It cannot be shown again, but you can reset it as often as you need.
      </p>
      <div class="issued-actions">
        <button v-if="!issued.invited" class="btn-quiet btn-small" @click="copyPassword">Copy password</button>
        <button class="btn-quiet btn-small" @click="issued = null">Done</button>
      </div>
    </div>

    <section class="panel add">
      <b>Add someone</b>
      <div class="add-grid">
        <label class="field">
          Full name
          <input v-model="form.name" type="text" placeholder="Mary Banda" autocomplete="off" />
        </label>
        <label class="field">
          Email <span class="muted">{{ emailHint(form.role_id) }}</span>
          <input v-model="form.email" :required="requiresEmail(form.role_id)" type="email" placeholder="mary@greenbuffet.zm" autocomplete="off" />
        </label>
        <label class="field">
          Username <span class="muted">(for staff without email)</span>
          <input v-model="form.username" type="text" placeholder="mary.banda" autocomplete="off" autocapitalize="off"
                 spellcheck="false" />
        </label>
        <label class="field">
          Staff number <span class="muted">(leave empty: one is given automatically)</span>
          <input v-model="form.employee_no" type="text" placeholder="automatic" autocomplete="off" />
        </label>
        <label class="field">
          Role
          <select v-model="form.role_id">
            <option v-for="r in roles" :key="r.id" :value="r.id">{{ r.label }}</option>
          </select>
        </label>
        <button class="btn-primary" :disabled="form.saving" @click="addUser">
          {{ form.saving ? 'Creating…' : 'Create account' }}
        </button>
      </div>
    </section>

    <h2>{{ users.length }} account{{ users.length === 1 ? '' : 's' }}</h2>
    <p v-if="loading" class="muted">Loading…</p>
    <div v-else class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Signs in as</th>
            <th>Role</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="u in users" :key="u.id">
            <td>
              <b>{{ u.name }}</b>
              <span v-if="u.id === session.user.value?.id" class="tag">you</span>
            </td>
            <td>{{ signsInAs(u) }}<span v-if="u.email && u.username" class="muted"> · @{{ u.username }}</span></td>
            <td>
              <select
                :value="u.role_id"
                :disabled="busyId === u.id"
                @change="changeRole(u, ($event.target as HTMLSelectElement).value, $event.target as HTMLSelectElement)"
              >
                <option v-for="r in roles" :key="r.id" :value="r.id">{{ r.label }}</option>
              </select>
            </td>
            <td>
              <span class="tag" :class="{ off: !u.is_active }">{{ u.is_active ? 'Active' : 'Disabled' }}</span>
              <span v-if="u.must_change_password" class="muted pending">
                {{ INVITED.includes(u.role_id) ? 'Invitation not used yet' : 'Temporary password' }}</span>
            </td>
            <td class="actions">
              <button class="btn-quiet btn-small" :disabled="busyId === u.id" @click="rename(u)">Rename</button>
              <button class="btn-quiet btn-small" :disabled="busyId === u.id" @click="changeEmail(u)">Email</button>
              <button v-if="INVITED.includes(u.role_id) && u.must_change_password && (u.role_id !== 'owner' || session.user.value?.role_id === 'owner')"
                      class="btn-quiet btn-small" :disabled="busyId === u.id" @click="resendInvite(u)">
                Send invitation again
              </button>
              <button v-else class="btn-quiet btn-small" :disabled="busyId === u.id" @click="resetPassword(u)">
                Reset password
              </button>
              <button
                v-if="u.id !== session.user.value?.id"
                class="btn-quiet btn-small"
                :disabled="busyId === u.id"
                @click="toggleActive(u)"
              >
                {{ u.is_active ? 'Disable' : 'Enable' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  
    <div v-if="promote.user" class="role-dialog" role="dialog" aria-modal="true" aria-labelledby="role-dialog-title">
      <form class="card" @submit.prevent="confirmRole">
        <h3 id="role-dialog-title">Change {{ promote.user.name }}'s role</h3>
        <p>{{ roleLabel(promote.user.role_id) }} to <b>{{ roleLabel(promote.role_id) }}</b>. Their staff record, staff number,
          attendance and pay history stay as they are. Their devices are signed out so the new permissions apply.</p>
        <template v-if="requiresEmail(promote.role_id)">
          <p class="muted small">{{ roleLabel(promote.role_id) }} accounts sign in with their own email, password and an
            emailed code, like owners. Any staff PIN is removed.</p>
          <label v-if="!promote.user.email" class="field">The employee’s own email address
            <input v-model="promote.email" type="email" required autocomplete="off" placeholder="name@example.com" />
          </label>
          <p class="muted small">After saving, they sign in with this email and confirm it with the code sent there; until then
            they can only finish setting up their account.</p>
        </template>
        <p v-if="promote.error" class="error" role="alert">{{ promote.error }}</p>
        <div class="row">
          <button class="btn-primary" type="submit" :disabled="promote.saving">{{ promote.saving ? 'Saving…' : 'Change role' }}</button>
          <button class="btn-quiet" type="button" :disabled="promote.saving" @click="promote.user = null">Cancel</button>
        </div>
      </form>
    </div>
  </AppShell>
</template>

<style scoped>
.add { margin-bottom: 0.6rem; }
.add > b { display: block; margin-bottom: 0.7rem; }
.add-grid { display: grid; gap: 0.7rem; grid-template-columns: 1fr; align-items: end; }
.issued {
  background: #11491f;
  color: #eaf7e4;
  border-radius: 16px;
  padding: 1rem 1.1rem;
  margin-bottom: 1rem;
}
.issued > b { display: block; }
.issued code {
  display: inline-block;
  font-size: 1.5rem;
  letter-spacing: 0.08em;
  background: rgba(255, 255, 255, 0.12);
  padding: 0.3rem 0.7rem;
  border-radius: 10px;
  margin: 0.45rem 0;
}
.issued .muted { color: #c8dec2; margin: 0 0 0.7rem; }
.issued-actions { display: flex; gap: 0.5rem; flex-wrap: wrap; }
.actions { display: flex; gap: 0.35rem; flex-wrap: wrap; }
td .tag + .tag, td b + .tag { margin-left: 0.4rem; }
.pending { display: block; margin-top: 0.2rem; }
tbody td:first-child { white-space: nowrap; }
tbody td { padding-top: 0.75rem; padding-bottom: 0.75rem; }

@media (min-width: 760px) {
  .add-grid { grid-template-columns: 1.2fr 1.4fr 0.9fr auto; }
}
.role-dialog { position: fixed; inset: 0; background: rgba(0, 0, 0, .45); display: grid; place-items: center; padding: 1rem; z-index: 50; }
.role-dialog .card { max-width: 480px; width: 100%; display: grid; gap: .6rem; }
</style>
