<!--
  A person's profile: your own at /profile, anyone else's at /team/<id>.

  The server decides which tabs a viewer may open and which actions they may
  take, and refuses the rest; this screen only shows what it is told. A
  cashier sees all of their own profile and nobody else's. A manager sees the
  team's work and attendance but not their sign-in history or pay unless
  their role allows it. The owners see everything, and neither owner can
  suspend, demote or archive the other.
-->
<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import Avatar from '../components/Avatar.vue'
import Icon from '../components/Icon.vue'
import ReportProblem from '../components/ReportProblem.vue'
import EmailChange from '../components/auth/EmailChange.vue'
import SignInMethods from '../components/auth/SignInMethods.vue'
import { useUnsavedChanges } from '../services/unsaved'
import { securedImage } from '../services/files'
import { START_PAGES, chime, noticeSound, startPage, textSize, theme } from '../services/preferences'
import { ApiError, PendingApproval, api, type DeviceSession, type Notice, type PersonalDetails, type Profile, type Role } from '../services/api'
import { kwacha } from '../services/money'
import { ago, clock } from '../services/presence'
import { forgetTrust, session } from '../stores/session'

const route = useRoute()
const router = useRouter()

const profile = ref<Profile | null>(null)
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
const notice = ref('')
const busy = ref(false)

const userId = computed(() => (route.params.id as string | undefined) ?? '')
const isMe = computed(() => !userId.value || userId.value === session.user.value?.id)
const base = computed(() => (isMe.value ? '/profile' : `/team/${userId.value}`))

const TAB_LABELS: Record<string, string> = {
  overview: 'Overview', activity: 'Activity', attendance: 'Attendance & shifts', permissions: 'Roles & permissions',
  logins: 'Sign-in history', sessions: 'Devices', employment: 'Employment', payroll: 'Pay & documents',
  security: 'Security', notifications: 'Notifications', support: 'Problem reports', preferences: 'Preferences',
}
const tabs = computed(() => {
  const list = [...(profile.value?.tabs ?? ['overview'])]
  if (isMe.value) list.push('preferences', 'notifications')
  if (isMe.value && session.can('tickets.report')) list.push('support')
  return list
})
// The tabs in four plain groups, so the list never runs off the screen.
const NAV_GROUPS: [string, string[]][] = [
  ['You', ['overview', 'preferences']],
  ['Work', ['attendance', 'activity', 'employment', 'payroll', 'permissions']],
  ['Security', ['security', 'logins', 'sessions']],
  ['Messages', ['notifications', 'support']],
]
const navGroups = computed(() => NAV_GROUPS
  .map(([name, list]) => ({ name, list: list.filter((t) => tabs.value.includes(t)) }))
  .filter((g) => g.list.length))
const tab = computed(() => {
  const asked = (route.params.tab as string | undefined) ?? 'overview'
  return tabs.value.includes(asked) ? asked : 'overview'
})

async function load() {
  error.value = ''
  try {
    profile.value = await api.get<Profile>(isMe.value ? '/profile/me' : `/team/${userId.value}`)
  } catch (e) {
    report(e, 'Could not load this profile.')
  }
}

function fail(e: unknown, fallback: string) {
  report(e, fallback)
}

// ---- the overview: my own details and photograph (1.42.0) ----
// One "Edit my details" button opens every field a person may change about
// themselves, in plain groups; Save sends them in one go.
const editing = ref(false)
const BLANK: PersonalDetails = { preferred_name: '', alt_phone: '', address: '', town: '', date_of_birth: '',
  emergency_name: '', emergency_phone: '', emergency_relation: '' }
const form = reactive({ name: '', phone: '', job_title: '', department: '', details: { ...BLANK } })
const formError = ref('')
function fillForm() {
  const p = profile.value
  form.name = p?.name ?? ''
  form.phone = p?.phone ?? ''
  form.job_title = p?.job_title ?? ''
  form.department = p?.department ?? ''
  form.details = { ...BLANK, ...(p?.details ?? {}) }
}
watch(() => [profile.value?.id, route.query.edit], () => {
  fillForm()
  editing.value = isMe.value && route.query.edit === '1'
}, { immediate: true })
function startEditing() { fillForm(); formError.value = ''; editing.value = true }
function cancelEditing() { fillForm(); formError.value = ''; editing.value = false }

const myDetails = computed(() => profile.value?.details ?? BLANK)
// How complete my profile is: the few things that help in an emergency.
const completeness = computed(() => {
  const p = profile.value
  if (!p) return { done: 0, total: 0, missing: [] as string[] }
  const d = myDetails.value
  const items: [string, boolean][] = [
    ['photograph', !!p.photo_id], ['phone number', !!p.phone], ['home address', !!d.address],
    ['emergency contact', !!(d.emergency_name && d.emergency_phone)],
  ]
  return { done: items.filter(([, ok]) => ok).length, total: items.length,
    missing: items.filter(([, ok]) => !ok).map(([n]) => n) }
})

async function saveDetails() {
  formError.value = ''
  if (form.name.trim().split(/\s+/).join(' ').length < 3) {
    formError.value = 'Your full name needs at least 3 letters.'
    return
  }
  busy.value = true
  try {
    const body: Record<string, unknown> = { name: form.name, phone: form.phone, details: form.details }
    if (profile.value?.can_edit_work) Object.assign(body, { job_title: form.job_title, department: form.department })
    profile.value = await api.put<Profile>('/profile/me', body)
    const me = session.user.value
    if (me && profile.value && me.name !== profile.value.name) session.update({ ...me, name: profile.value.name })
    editing.value = false
    notice.value = 'Your details are saved.'
  } catch (e) {
    formError.value = e instanceof ApiError ? e.message : 'Could not save your details. Try again.'
  } finally {
    busy.value = false
  }
}

function fmtDate(iso: string) {
  return iso ? new Date(iso + 'T12:00:00').toLocaleDateString('en-ZM', { day: 'numeric', month: 'long', year: 'numeric' }) : ''
}

const photoInput = ref<HTMLInputElement | null>(null)
async function choosePhoto(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  busy.value = true
  try {
    const { photo_id } = await api.uploadPhoto(file)
    if (session.user.value) session.user.value = { ...session.user.value, photo_id }
    await load()
  } catch (e) {
    fail(e, 'Could not store the photograph.')
  } finally {
    busy.value = false
    if (photoInput.value) photoInput.value.value = ''
  }
}
async function removePhoto() {
  busy.value = true
  try {
    await api.del('/profile/me/photo')
    if (session.user.value) session.user.value = { ...session.user.value, photo_id: null }
    await load()
  } catch (e) {
    fail(e, 'Could not remove the photograph.')
  } finally {
    busy.value = false
  }
}

// ---- account actions ----
const asking = ref<'' | 'suspend' | 'archive'>('')
const reason = ref('')
const tempPassword = ref('')

async function act(path: string, body?: unknown, done?: string) {
  busy.value = true
  error.value = ''
  try {
    profile.value = await api.post<Profile>(`/team/${userId.value}/${path}`, body)
    asking.value = ''
    reason.value = ''
    if (done) notice.value = done
  } catch (e) {
    fail(e, 'That did not work.')
  } finally {
    busy.value = false
  }
}
async function resetPassword() {
  if (!profile.value) return
  busy.value = true
  try {
    const r = await api.resetUserPassword(profile.value.id)
    tempPassword.value = r.temporary_password
    await load()
  } catch (e) {
    fail(e, 'Could not reset the password.')
  } finally {
    busy.value = false
  }
}

// ---- trusted devices and the owners' sign-in policy ----
const policyForm = ref({ roles: [] as string[], trust_days: 7, owner_alerts: 'privileged', password: '' })
const policyMsg = ref('')
const ROLE_NAMES: Record<string, string> = {
  owner: 'Owners', it: 'IT', manager: 'Managers', accountant: 'Accountants', analyst: 'Business analysts',
  cashier: 'Cashiers', kitchen: 'Kitchen',
}
async function untrust(id?: string) {
  busy.value = true
  try {
    data.value.trusted = await api.post(id ? `/auth/trusted/${id}/revoke` : '/auth/trusted/revoke-all', {})
    if (!id && session.user.value) forgetTrust(session.user.value.email ?? session.user.value.id)
  } catch (e) {
    fail(e, 'Could not remove the trusted device.')
  } finally {
    busy.value = false
  }
}
async function savePolicy() {
  busy.value = true
  policyMsg.value = ''
  try {
    data.value.policy = await api.put('/auth/policy', {
      two_step_roles: policyForm.value.roles, trust_days: Number(policyForm.value.trust_days),
      owner_alerts: policyForm.value.owner_alerts, password: policyForm.value.password,
    })
    policyForm.value.password = ''
    policyMsg.value = 'Saved. The other owners have been told.'
  } catch (e) {
    fail(e, 'Could not save the sign-in policy.')
  } finally {
    busy.value = false
  }
}

// ---- tab data, loaded when a tab opens ----
const data = ref<Record<string, any>>({})
const days = ref(30)
const roles = ref<Role[]>([])
const newRole = ref('')

async function loadTab() {
  if (!profile.value) return
  const id = profile.value.id
  const t = tab.value
  try {
    if (t === 'activity') data.value.activity = await api.get(`/team/${id}/activity?days=${days.value}`)
    if (t === 'attendance') data.value.attendance = await api.get(`/team/${id}/attendance`)
    if (t === 'permissions') {
      data.value.permissions = await api.get(`/team/${id}/permissions`)
      newRole.value = profile.value.role_id
      if (profile.value.can.change_role && !roles.value.length) roles.value = await api.roles()
    }
    if (t === 'logins') data.value.logins = await api.get(`/team/${id}/logins`)
    if (t === 'sessions' || t === 'security') data.value.sessions = await api.get(`/team/${id}/sessions`)
    if (t === 'security' && isMe.value) {
      data.value.trusted = await api.get('/auth/trusted')
      const myRole = session.user.value?.role_id
      if (myRole === 'owner' || myRole === 'it') {
        data.value.policy = await api.get('/auth/policy')
        policyForm.value = { roles: [...data.value.policy.two_step_roles], trust_days: data.value.policy.trust_days,
                             owner_alerts: data.value.policy.owner_alerts, password: '' }
      }
    }
    if (t === 'employment') data.value.employment = await api.get(`/team/${id}/employment`)
    if (t === 'payroll') data.value.payroll = await api.get(`/team/${id}/payroll`)
    if (t === 'notifications') data.value.notices = await api.get<Notice[]>('/notifications?limit=100')
    if (t === 'support') {
      data.value.tickets = await api.get('/tickets/mine')
      loadShots()
    }
  } catch (e) {
    fail(e, 'Could not load this tab.')
  }
}

watch(() => [route.fullPath], async () => {
  notice.value = ''
  if (!profile.value || profile.value.id !== (userId.value || session.user.value?.id)) await load()
  await loadTab()
}, { immediate: true })

async function changeRole() {
  if (!profile.value || newRole.value === profile.value.role_id) return
  busy.value = true
  try {
    await api.patchUser(profile.value.id, { role_id: newRole.value })
    notice.value = 'Role changed. Their devices were signed out so the new permissions apply at once.'
    await load()
    await loadTab()
  } catch (e) {
    fail(e, 'Could not change the role.')
  } finally {
    busy.value = false
  }
}

async function revoke(s?: DeviceSession, everything = false) {
  if (!profile.value) return
  busy.value = true
  try {
    const r = await api.post<{ ended: number }>(`/team/${profile.value.id}/sessions/revoke`,
      s ? { session_id: s.id } : { include_this: everything })
    notice.value = r.ended ? `${r.ended} device${r.ended === 1 ? '' : 's'} signed out.` : 'No other devices were signed in.'
    if (s?.this_device || (everything && isMe.value)) {
      session.signOut()
      router.replace('/login')
      return
    }
    await loadTab()
  } catch (e) {
    fail(e, 'Could not sign that device out.')
  } finally {
    busy.value = false
  }
}

// ---- two-step sign-in (emailed codes; the authenticator app is retired) ----
const recovery = ref<string[]>([])
const newCodesPw = ref('')

async function newRecoveryCodes() {
  busy.value = true
  try {
    const r = await api.post<{ recovery_codes: string[] }>('/auth/two-step/recovery-codes', { password: newCodesPw.value })
    recovery.value = r.recovery_codes
    newCodesPw.value = ''
  } catch (e) {
    fail(e, 'Could not make new codes.')
  } finally {
    busy.value = false
  }
}

// ---- lost access to a mailbox: an owner replaces it (other owner approves for an owner) ----
const recoverForm = ref({ open: false, new_email: '', identity_check: '', reason: '' })
useUnsavedChanges(() => (recoverForm.value.open ? [recoverForm.value.new_email, recoverForm.value.identity_check, recoverForm.value.reason].join('') : ''))
async function recoverEmail() {
  await act('email-recovery', { new_email: recoverForm.value.new_email.trim(),
    identity_check: recoverForm.value.identity_check.trim(), reason: recoverForm.value.reason.trim() },
  'Email address replaced. It is not confirmed yet: they confirm it under Security before any code or link goes there.')
  if (!error.value) recoverForm.value = { open: false, new_email: '', identity_check: '', reason: '' }
}

// ---- email: confirm, change, use for two-step ----
const emailStep = ref<'' | 'verify'>('')
const emailCode = ref('')
const emailMsg = ref('')

async function emailCall(fn: () => Promise<void>, fallback: string) {
  busy.value = true
  error.value = ''
  try {
    await fn()
  } catch (e) {
    fail(e, fallback)
  } finally {
    busy.value = false
  }
}
const startVerify = () => emailCall(async () => {
  const r = await api.post<{ sent_to: string }>('/auth/email/verify/start')
  emailMsg.value = `Code sent to ${r.sent_to}. It works for 5 minutes.`
  emailStep.value = 'verify'
  emailCode.value = ''
}, 'Could not send the code.')
const confirmVerify = () => emailCall(async () => {
  await api.post('/auth/email/verify/confirm', { code: emailCode.value })
  emailStep.value = ''
  emailMsg.value = 'Email address confirmed.'
  if (session.user.value) session.user.value = { ...session.user.value, email_verified: true }
  await load()
}, 'That code did not work.')
const useEmailCodes = () => emailCall(async () => {
  const r = await api.post<{ recovery_codes: string[] }>('/auth/email/two-step', { method: 'email' })
  if (r.recovery_codes.length) recovery.value = r.recovery_codes
  if (session.user.value) session.user.value = { ...session.user.value, two_step_required: false, two_step_method: 'email', totp_enabled: false }
  emailMsg.value = 'Signing in now asks for a code sent to your email.'
  await load()
}, 'Could not change it.')

// ---- notices: unread first if asked, twenty at a time ----
const noticeView = reactive({ only: 'all' as 'all' | 'unread', show: 20 })
const noticesShown = computed(() => {
  const all = (data.value.notices ?? []) as Notice[]
  return (noticeView.only === 'unread' ? all.filter((n) => !n.read) : all).slice(0, noticeView.show)
})
const noticesTotal = computed(() => {
  const all = (data.value.notices ?? []) as Notice[]
  return noticeView.only === 'unread' ? all.filter((n) => !n.read).length : all.length
})

// ---- my activity: a timeline that can be filtered and searched ----
const KINDS: [string, string, RegExp][] = [
  ['signin', 'Signing in', /sign|password|two-step|locked|unlock|session/i],
  ['money', 'Money and orders', /order|payment|refund|till|cash|discount|mobile money|card|journal|payroll/i],
  ['stock', 'Stock and menu', /stock|ingredient|purchase|menu|product|shopping|bought/i],
  ['people', 'People and accounts', /account|role|staff|employee|leave|clock/i],
]
const actView = reactive({ kind: '', q: '', show: 30 })
const kindOf = (action: string) => KINDS.find(([, , re]) => re.test(action))?.[0] ?? 'other'
const actions = computed(() => {
  const rows = ((data.value.activity?.recent ?? []) as { action: string; detail: string; at: string }[])
  const q = actView.q.trim().toLowerCase()
  return rows.filter((a) => (!actView.kind || kindOf(a.action) === actView.kind)
    && (!q || `${a.action} ${a.detail}`.toLowerCase().includes(q)))
})
const actionDays = computed(() => {
  const out: { day: string; rows: typeof actions.value }[] = []
  for (const a of actions.value.slice(0, actView.show)) {
    const day = new Date(a.at).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'Africa/Lusaka' })
    const last = out[out.length - 1]
    if (last && last.day === day) last.rows.push(a)
    else out.push({ day, rows: [a] })
  }
  return out
})
const timeOnly = (iso: string) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka' })

// ---- problem reports: progress and pictures ----
const reporting = ref(false)
const shots = ref<Record<string, string>>({})
const STEPS = [['new', 'Sent'], ['investigating', 'IT is looking'], ['waiting', 'Waiting on you'], ['resolved', 'Fixed']]
function stepIndex(status: string) {
  if (status === 'closed') return 3
  return Math.max(0, STEPS.findIndex(([s]) => s === status))
}
async function loadShots() {
  for (const t of (data.value.tickets ?? []) as { id: string; screenshots?: string[] }[]) {
    for (const id of t.screenshots ?? []) {
      if (shots.value[id]) continue
      try {
        shots.value = { ...shots.value, [id]: await securedImage(`/tickets/${t.id}/screenshots/${id}`) }
      } catch {
        /* shown as missing */
      }
    }
  }
}
async function afterReport() {
  reporting.value = false
  data.value.tickets = await api.get('/tickets/mine')
  loadShots()
}

// ---- notices ----
async function savePrefs(kind: string, on: boolean) {
  if (!profile.value?.preferences) return
  try {
    profile.value = await api.put<Profile>('/profile/me', { notify: { [kind]: on } })
  } catch (e) {
    fail(e, 'Could not save.')
  }
}
async function readAll() {
  await api.post('/notifications/read', { all: true })
  session.unread.value = 0
  await loadTab()
}

const statusClass = (s: string) => (s === 'online' ? '' : s === 'away' || s === 'lost' ? 'warn' : 'neutral')
const money = (n: number) => kwacha(n)
const fmtDay = (d: string) => new Date(d).toLocaleDateString('en-ZM', { weekday: 'short', day: 'numeric', month: 'short' })
const fmtTime = (d: string | null) => (d ? new Date(d).toLocaleTimeString('en-ZM', { hour: '2-digit', minute: '2-digit' }) : '—')
const hours = (a: string, b: string | null) => {
  const ms = (b ? new Date(b).getTime() : Date.now()) - new Date(a).getTime()
  return `${Math.floor(ms / 3600000)} h ${Math.round((ms % 3600000) / 60000)} min`
}
const variance = (v: number | null) => (v === null ? 'Open' : v === 0 ? 'Exact' : v > 0 ? `+${kwacha(v)}` : `−${kwacha(-v)}`)
</script>

<template>
  <AppShell>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="pending" class="notice">{{ pending }}</p>
    <p v-if="!profile && !error" class="muted">Loading…</p>

    <template v-if="profile">
      <p v-if="!isMe" class="crumb"><RouterLink to="/team">Team</RouterLink> / {{ profile.name }}</p>

      <!-- the owner must set up two-step sign-in before anything else -->
      <section v-if="isMe && session.user.value?.two_step_required" class="card home-banner warn">
        <Icon name="shield" :size="22" />
        <div class="text">
          <b>Owner accounts must use two-step sign-in</b>
          <span>Confirm your email address and turn on email codes below. The rest of the system opens once they are on.</span>
        </div>
      </section>

      <section class="card head">
        <div class="pic">
          <Avatar :user-id="profile.id" :name="profile.name" :photo-id="profile.photo_id" :size="88"
                  :status="profile.presence.status" :suspended="profile.account.code === 'suspended' || profile.account.code === 'archived'" />
          <template v-if="isMe">
            <input ref="photoInput" type="file" accept="image/jpeg,image/png,image/webp" class="sr" @change="choosePhoto" />
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="photoInput?.click()"><Icon name="camera" :size="16" /> {{ profile.photo_id ? 'Change' : 'Add photo' }}</button>
            <button v-if="profile.photo_id" class="link small" :disabled="busy" @click="removePhoto">Remove</button>
          </template>
        </div>
        <div class="who">
          <h1>{{ profile.name }}</h1>
          <p class="job">{{ profile.job_title }}<template v-if="profile.job_title !== profile.role_label"> · {{ profile.role_label }}</template><template v-if="profile.department"> · {{ profile.department }}</template></p>
          <div class="tags">
            <span class="pill" :class="statusClass(profile.presence.status)">{{ profile.presence.label }}</span>
            <span class="pill" :class="profile.duty.on_duty ? '' : profile.duty.on_leave ? 'warn' : 'neutral'">{{ profile.duty_label }}</span>
            <span class="pill" :class="profile.account.code === 'active' ? '' : profile.account.code === 'new' ? 'warn' : 'danger'">{{ profile.account.label }}</span>
            <span v-if="profile.two_step.enabled" class="pill"><Icon name="shield" :size="13" /> Two-step on</span>
          </div>
          <p class="muted small">
            {{ profile.presence.status === 'online' ? 'Active now' : `Last active ${ago(profile.presence.last_active).toLowerCase()}` }}
            <template v-if="profile.presence.devices"> · {{ profile.presence.devices }} device{{ profile.presence.devices === 1 ? '' : 's' }} connected</template>
          </p>
          <p v-if="profile.suspended_reason && profile.account.code !== 'active'" class="reason">Reason: {{ profile.suspended_reason }}</p>
        </div>
        <div v-if="isMe" class="acts">
          <RouterLink v-if="tab !== 'overview' || !editing" :to="`${base}/overview?edit=1`" class="btn btn-primary btn-sm"
                      @click="startEditing"><Icon name="edit" :size="16" /> Edit my details</RouterLink>
        </div>
        <div v-if="!isMe" class="acts">
          <button v-if="profile.can.reset_password" class="btn btn-outline btn-sm" :disabled="busy" @click="resetPassword">Reset password</button>
          <button v-if="profile.can.suspend" class="btn btn-danger btn-sm" :disabled="busy" @click="asking = 'suspend'">Suspend</button>
          <button v-if="profile.can.restore" class="btn btn-primary btn-sm" :disabled="busy" @click="act('restore', undefined, 'Access restored.')">Restore access</button>
          <button v-if="profile.can.archive" class="btn btn-ghost btn-sm" :disabled="busy" @click="asking = 'archive'">Archive</button>
        </div>
      </section>

      <form v-if="asking" class="card ask" @submit.prevent="act(asking, { reason }, asking === 'suspend' ? 'Suspended. Their devices were signed out.' : 'Archived.')">
        <b>{{ asking === 'suspend' ? `Suspend ${profile.name}` : `Archive ${profile.name}` }}</b>
        <p class="muted small">
          {{ asking === 'suspend'
            ? 'They are signed out everywhere at once and cannot sign in until an owner or manager restores access.'
            : 'For someone who has left. The account is switched off and leaves the directory; everything they did stays in the records.' }}
        </p>
        <input v-model="reason" class="input" placeholder="Reason (kept with the account)" maxlength="200" required minlength="3" />
        <div class="row">
          <button class="btn btn-sm" :class="asking === 'suspend' ? 'btn-danger' : 'btn-primary'" :disabled="busy || reason.trim().length < 3">{{ asking === 'suspend' ? 'Suspend' : 'Archive' }}</button>
          <button type="button" class="btn btn-ghost btn-sm" @click="asking = ''">Cancel</button>
        </div>
      </form>

      <section v-if="tempPassword" class="card ask">
        <b>Temporary password for {{ profile.name }}</b>
        <p class="temp">{{ tempPassword }}</p>
        <p class="muted small">Shown once. Give it to them in person; they choose their own at the next sign-in. Their devices were signed out.</p>
        <button class="btn btn-ghost btn-sm" @click="tempPassword = ''">Done</button>
      </section>

      <p v-if="notice" class="ok">{{ notice }}</p>

      <div class="pbody">
      <nav class="pnav" aria-label="Profile sections">
        <div v-for="g in navGroups" :key="g.name" class="pgroup">
          <span class="pgroup-name">{{ g.name }}</span>
          <RouterLink v-for="t in g.list" :key="t" :to="`${base}/${t}`" :class="{ on: tab === t }"
                      :aria-current="tab === t ? 'page' : undefined">{{ TAB_LABELS[t] }}</RouterLink>
        </div>
      </nav>
      <div class="pcontent">

      <!-- ===== overview ===== -->
      <section v-if="tab === 'overview'" class="stack">
        <!-- my details: one clear place to see and change everything about me -->
        <div v-if="isMe && !editing && completeness.missing.length" class="card complete">
          <div class="meter" role="img" :aria-label="`${completeness.done} of ${completeness.total} done`">
            <span :style="{ width: `${(completeness.done / completeness.total) * 100}%` }" />
          </div>
          <p><b>Your profile is {{ completeness.done }} of {{ completeness.total }} complete.</b>
            Still to add: {{ completeness.missing.join(', ') }}.</p>
          <button class="btn btn-primary btn-sm" @click="startEditing"><Icon name="edit" :size="16" /> Add them now</button>
        </div>

        <form v-if="isMe && editing" class="card editor" novalidate @submit.prevent="saveDetails">
          <div class="card-head">
            <h3>Edit my details</h3>
            <span class="muted small">Only you can change these</span>
          </div>

          <fieldset>
            <legend><Icon name="user" :size="16" /> Name</legend>
            <div class="grid2">
              <label class="f"><span>Full name</span>
                <input v-model="form.name" class="input" autocomplete="name" maxlength="80" required /></label>
              <label class="f"><span>What people call you <i>optional</i></span>
                <input v-model="form.details.preferred_name" class="input" autocomplete="nickname" maxlength="40" placeholder="e.g. Josh" /></label>
            </div>
          </fieldset>

          <fieldset>
            <legend><Icon name="phone" :size="16" /> Contact</legend>
            <div class="grid2">
              <label class="f"><span>Phone number</span>
                <input v-model="form.phone" class="input" type="tel" inputmode="tel" autocomplete="tel" maxlength="24" placeholder="0977 000000" /></label>
              <label class="f"><span>Second phone <i>optional</i></span>
                <input v-model="form.details.alt_phone" class="input" type="tel" inputmode="tel" maxlength="24" placeholder="0966 000000" /></label>
            </div>
            <p class="hint">Email address: <b>{{ profile.email || 'none' }}</b>.
              <RouterLink :to="`${base}/security`">Change it under Security</RouterLink> (a code is sent to both addresses).</p>
          </fieldset>

          <fieldset>
            <legend><Icon name="home" :size="16" /> Home</legend>
            <div class="grid2">
              <label class="f wide"><span>Home address</span>
                <input v-model="form.details.address" class="input" autocomplete="street-address" maxlength="160" placeholder="House number, street, area" /></label>
              <label class="f"><span>Town</span>
                <input v-model="form.details.town" class="input" autocomplete="address-level2" maxlength="60" placeholder="Kitwe" /></label>
              <label class="f"><span>Date of birth <i>optional</i></span>
                <input v-model="form.details.date_of_birth" class="input" type="date" autocomplete="bday" /></label>
            </div>
          </fieldset>

          <fieldset>
            <legend><Icon name="alert" :size="16" /> Emergency contact</legend>
            <p class="hint">Who we call if something happens to you at work.</p>
            <div class="grid3">
              <label class="f"><span>Name</span>
                <input v-model="form.details.emergency_name" class="input" maxlength="80" /></label>
              <label class="f"><span>Phone</span>
                <input v-model="form.details.emergency_phone" class="input" type="tel" inputmode="tel" maxlength="24" /></label>
              <label class="f"><span>Relationship</span>
                <input v-model="form.details.emergency_relation" class="input" maxlength="40" placeholder="e.g. Sister" /></label>
            </div>
          </fieldset>

          <fieldset v-if="profile.can_edit_work">
            <legend><Icon name="users" :size="16" /> Work</legend>
            <div class="grid2">
              <label class="f"><span>Job title</span>
                <input v-model="form.job_title" class="input" maxlength="60" /></label>
              <label class="f"><span>Department</span>
                <input v-model="form.department" class="input" maxlength="40" /></label>
            </div>
          </fieldset>

          <p v-if="formError" class="error" role="alert">{{ formError }}</p>
          <div class="editor-actions">
            <button class="btn btn-primary" :disabled="busy">{{ busy ? 'Saving…' : 'Save my details' }}</button>
            <button type="button" class="btn btn-ghost" :disabled="busy" @click="cancelEditing">Cancel</button>
          </div>
        </form>

        <div v-else class="split">
          <div class="card">
            <div class="card-head"><h3>{{ isMe ? 'My details' : 'Personal details' }}</h3>
              <button v-if="isMe" class="btn btn-primary btn-sm" @click="startEditing"><Icon name="edit" :size="16" /> Edit my details</button>
            </div>
            <dl class="facts">
              <dt>Full name</dt><dd>{{ profile.name }}<template v-if="profile.details?.preferred_name"> ({{ profile.details.preferred_name }})</template></dd>
              <dt>Phone</dt><dd>{{ profile.phone || '—' }}<template v-if="profile.details?.alt_phone"> · {{ profile.details.alt_phone }}</template></dd>
              <dt>Email</dt><dd>{{ profile.email || '—' }}
                <span v-if="profile.email" class="pill" :class="profile.email_verified ? '' : 'warn'">{{ profile.email_verified ? 'Confirmed' : 'Not confirmed' }}</span></dd>
              <template v-if="profile.details">
                <dt>Home</dt><dd>{{ [profile.details.address, profile.details.town].filter(Boolean).join(', ') || '—' }}</dd>
                <dt>Date of birth</dt><dd>{{ fmtDate(profile.details.date_of_birth) || '—' }}</dd>
                <dt>Emergency contact</dt>
                <dd><template v-if="profile.details.emergency_name">{{ profile.details.emergency_name }}<template v-if="profile.details.emergency_relation"> ({{ profile.details.emergency_relation }})</template><template v-if="profile.details.emergency_phone"> · {{ profile.details.emergency_phone }}</template></template>
                  <template v-else>—</template></dd>
              </template>
            </dl>
          </div>

          <div class="card">
            <div class="card-head"><h3>Work and account</h3></div>
            <dl class="facts">
              <dt>Role</dt><dd>{{ profile.role_label }}</dd>
              <dt>Job title</dt><dd>{{ profile.job_title || '—' }}</dd>
              <dt>Department</dt><dd>{{ profile.department || '—' }}</dd>
              <dt>Staff number</dt><dd>{{ profile.employee_number || 'Not on the staff list' }}</dd>
              <dt>Employment</dt><dd>{{ profile.employment_status }}<template v-if="profile.start_date"> since {{ new Date(profile.start_date).toLocaleDateString('en-ZM', { day: 'numeric', month: 'short', year: 'numeric' }) }}</template></dd>
              <dt>Account</dt><dd>{{ profile.account.label }}</dd>
              <dt>Today</dt>
              <dd>
                <template v-if="profile.duty.on_duty">Clocked in at {{ fmtTime(profile.duty.since) }}</template>
                <template v-else-if="profile.duty.on_leave">On approved leave</template>
                <template v-else>Not clocked in</template>
                <template v-if="profile.duty.till_open"> · till open since {{ fmtTime(profile.duty.till_since) }}</template>
              </dd>
              <dt>Account made</dt><dd>{{ profile.created_at ? clock(profile.created_at) : '—' }}<template v-if="profile.created_by"> by {{ profile.created_by }}</template></dd>
            </dl>
            <p v-if="isMe" class="muted small note">
              {{ profile.can_edit_work ? 'Your role, pay and staff number are changed in Staff, with the other owner’s approval where needed.'
                : 'Your role, pay, job title and staff number are changed by an owner or manager.' }}</p>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h3>Responsibilities</h3>
            <RouterLink v-if="tabs.includes('permissions')" :to="`${base}/permissions`" class="link">See each one</RouterLink>
          </div>
          <p class="muted small">{{ profile.role_label }}: {{ profile.responsibilities.reduce((n, g) => n + g.items.length, 0) }} things, in {{ profile.responsibilities.length }} areas.</p>
          <ul class="areas">
            <li v-for="g in profile.responsibilities" :key="g.area">
              <span>{{ g.area }}</span><b>{{ g.items.length }}</b>
            </li>
          </ul>
          <div v-if="isMe" class="quick">
            <RouterLink :to="`${base}/security`" class="btn btn-outline btn-sm"><Icon name="lock" :size="16" /> Password and sign-in</RouterLink>
            <RouterLink :to="`${base}/preferences`" class="btn btn-outline btn-sm"><Icon name="settings" :size="16" /> Preferences</RouterLink>
            <RouterLink :to="`${base}/attendance`" class="btn btn-outline btn-sm"><Icon name="clock" :size="16" /> My hours</RouterLink>
          </div>
        </div>
      </section>

      <!-- ===== preferences (this device) ===== -->
      <section v-if="tab === 'preferences' && isMe" class="stack">
        <div class="card">
          <div class="card-head"><h3>Appearance</h3></div>
          <p class="muted small">Saved on this device only, so the kitchen screen and the counter can differ.</p>
          <div class="choices" role="radiogroup" aria-label="Colours">
            <label v-for="[v, l, d] in [['dark', 'Green', 'The Green Buffet look'], ['light', 'Light', 'Dark text on white'], ['system', 'Match this device', 'Follows the phone or computer']]"
                   :key="v" class="choice" :class="{ on: theme === v }">
              <input v-model="theme" type="radio" name="theme" :value="v" />
              <span class="swatch" :class="v" aria-hidden="true" />
              <b>{{ l }}</b><small>{{ d }}</small>
            </label>
          </div>
          <div class="choices" role="radiogroup" aria-label="Text size">
            <label v-for="[v, l] in [['normal', 'Normal text'], ['large', 'Larger text'], ['larger', 'Largest text']]" :key="v"
                   class="choice" :class="{ on: textSize === v }">
              <input v-model="textSize" type="radio" name="size" :value="v" />
              <b :style="{ fontSize: v === 'normal' ? '1rem' : v === 'large' ? '1.08rem' : '1.16rem' }">Aa</b><small>{{ l }}</small>
            </label>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>When I sign in</h3></div>
          <label class="field-row">
            <span>Open this page first</span>
            <select v-model="startPage" class="input inline">
              <option v-for="p in START_PAGES.filter((x) => x.needs.every(session.can))" :key="p.path" :value="p.path">{{ p.label }}</option>
            </select>
          </label>
        </div>
        <div class="card">
          <div class="card-head"><h3>Sounds</h3></div>
          <label class="switch-row">
            <input v-model="noticeSound" type="checkbox" />
            <span>Play a short sound when a new notice arrives</span>
          </label>
          <button class="link small" @click="chime">Play it now</button>
          <p class="muted small">The kitchen display has its own sound for new orders, switched on and off there.
            Which notices you get is set under <RouterLink :to="`${base}/notifications`">Notifications</RouterLink>.</p>
        </div>
        <div class="card">
          <div class="card-head"><h3>Your details</h3></div>
          <p class="muted small">Your name, phone, address, emergency contact and photograph are on the <RouterLink :to="`${base}/overview?edit=1`">Overview</RouterLink>, under <b>Edit my details</b>;
            your password, email and two-step sign-in under <RouterLink :to="`${base}/security`">Security</RouterLink>.</p>
        </div>
      </section>

      <!-- ===== activity ===== -->
      <section v-if="tab === 'activity'">
        <div class="row between">
          <p class="muted">Work recorded in the system under {{ isMe ? 'your' : `${profile.name}'s` }} name.</p>
          <select v-model.number="days" class="input inline" @change="loadTab">
            <option :value="7">Last 7 days</option><option :value="30">Last 30 days</option><option :value="90">Last 90 days</option>
          </select>
        </div>
        <template v-if="data.activity">
          <p v-if="!data.activity.groups.length" class="home-empty">Nothing recorded in this period.</p>
          <div class="groups">
            <div v-for="g in data.activity.groups" :key="g.title" class="card">
              <div class="card-head"><h3>{{ g.title }}</h3></div>
              <ul class="home-list">
                <li v-for="r in g.rows" :key="r.label"><span>{{ r.label }}</span><b class="num">{{ r.money !== undefined ? money(r.money) : r.count }}</b></li>
              </ul>
            </div>
          </div>
          <div v-if="data.activity.tills.length" class="card">
            <div class="card-head"><h3>Till counts</h3></div>
            <ul class="home-list">
              <li v-for="(t, i) in data.activity.tills" :key="i">
                <div><span>{{ clock(t.closed_at) }}</span><p v-if="t.note" class="sub">{{ t.note }}</p></div>
                <span><b class="num" :class="t.variance_ngwee < 0 ? 'bad' : ''">{{ variance(t.variance_ngwee) }}</b>
                  <span v-if="t.variance_ngwee !== 0" class="muted small"> · {{ t.reviewed ? 'reviewed' : 'not reviewed' }}</span></span>
              </li>
            </ul>
          </div>
          <div class="card">
            <div class="card-head"><h3>Recent actions</h3><span class="muted small">{{ actions.length }} shown of {{ data.activity.recent.length }}</span></div>
            <div class="filters">
              <button class="chip" :class="{ on: !actView.kind }" @click="actView.kind = ''; actView.show = 30">All</button>
              <button v-for="[k, l] in KINDS" :key="k" class="chip" :class="{ on: actView.kind === k }" @click="actView.kind = k; actView.show = 30">{{ l }}</button>
              <input v-model="actView.q" type="search" class="input inline grow" placeholder="Search actions" aria-label="Search actions" />
            </div>
            <p v-if="!actions.length" class="home-empty">Nothing matches.</p>
            <div v-for="d in actionDays" :key="d.day" class="day">
              <h4>{{ d.day }}</h4>
              <ul class="timeline">
                <li v-for="(a, i) in d.rows" :key="i" :class="kindOf(a.action)">
                  <span class="time">{{ timeOnly(a.at) }}</span>
                  <div><b>{{ a.action }}</b><span v-if="a.detail" class="muted"> · {{ a.detail }}</span></div>
                </li>
              </ul>
            </div>
            <button v-if="actions.length > actView.show" class="btn btn-ghost btn-sm" @click="actView.show += 30">Show more</button>
            <p class="muted small note">{{ data.activity.note }}</p>
          </div>
        </template>
      </section>

      <!-- ===== attendance ===== -->
      <section v-if="tab === 'attendance' && data.attendance">
        <p class="info-note">{{ data.attendance.note }}</p>
        <p v-if="!data.attendance.on_staff_list" class="home-empty">Not on the staff list, so there is no clocking.
          <RouterLink v-if="session.can('hr.manage')" to="/people">Add them on the staff list</RouterLink></p>
        <div class="kpis">
          <div class="kpi"><span class="kpi-label">Hours, last 30 days</span><span class="kpi-value">{{ data.attendance.hours_30_days }}</span></div>
          <div class="kpi"><span class="kpi-label">Days worked</span><span class="kpi-value">{{ data.attendance.days_30 }}</span></div>
          <div class="kpi"><span class="kpi-label">Now</span><span class="kpi-value small-value">{{ data.attendance.duty.on_duty ? 'On duty' : data.attendance.duty.on_leave ? 'On leave' : 'Off duty' }}</span></div>
        </div>
        <div class="split">
          <div class="card">
            <div class="card-head"><h3>Clocking</h3></div>
            <p v-if="!data.attendance.clocking.length" class="home-empty">No clocking in the last 30 days.</p>
            <div class="table-wrap">
              <table v-if="data.attendance.clocking.length" class="table">
                <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Hours</th></tr></thead>
                <tbody><tr v-for="(c, i) in data.attendance.clocking" :key="i">
                  <td>{{ fmtDay(c.day) }}</td><td>{{ fmtTime(c.in) }}</td><td>{{ c.out ? fmtTime(c.out) : 'Still in' }}</td><td>{{ hours(c.in, c.out) }}</td>
                </tr></tbody>
              </table>
            </div>
          </div>
          <div class="col">
            <div class="card">
              <div class="card-head"><h3>Tills</h3></div>
              <p v-if="!data.attendance.tills.length" class="home-empty">No tills opened.</p>
              <ul class="home-list">
                <li v-for="(t, i) in data.attendance.tills" :key="i"><span>{{ clock(t.opened_at) }}</span><b class="num">{{ variance(t.variance_ngwee) }}</b></li>
              </ul>
            </div>
            <div class="card">
              <div class="card-head"><h3>Leave</h3></div>
              <p v-if="!data.attendance.leave.length" class="home-empty">No leave requested.</p>
              <ul class="home-list">
                <li v-for="(l, i) in data.attendance.leave" :key="i">
                  <span>{{ fmtDay(l.start) }} – {{ fmtDay(l.end) }} · {{ l.days }} day{{ l.days === 1 ? '' : 's' }}</span>
                  <span class="pill" :class="l.status === 'approved' ? '' : l.status === 'pending' ? 'warn' : 'neutral'">{{ l.status }}</span>
                </li>
              </ul>
            </div>
          </div>
        </div>
      </section>

      <!-- ===== roles and permissions ===== -->
      <section v-if="tab === 'permissions' && data.permissions" class="stack">
        <div class="card">
          <div class="card-head"><h3>{{ data.permissions.role_label }}</h3></div>
          <p class="muted">{{ data.permissions.description }}</p>
          <form v-if="profile.can.change_role" class="row role-form" @submit.prevent="changeRole">
            <label class="label" for="role">Change role</label>
            <select id="role" v-model="newRole" class="input inline">
              <option v-for="r in roles" :key="r.id" :value="r.id">{{ r.label }}</option>
            </select>
            <button class="btn btn-primary btn-sm" :disabled="busy || newRole === profile.role_id">Change</button>
            <RouterLink v-if="session.can('roles.manage')" to="/roles" class="link">Edit what each role may do</RouterLink>
          </form>
        </div>
        <div class="groups">
          <div v-for="g in data.permissions.groups" :key="g.area" class="card">
            <div class="card-head"><h3>{{ g.area }}</h3></div>
            <ul class="ticks"><li v-for="p in g.items" :key="p">{{ p }}</li></ul>
          </div>
        </div>
      </section>

      <!-- ===== sign-in history ===== -->
      <section v-if="tab === 'logins' && data.logins" class="card">
        <div class="card-head"><h3>Sign-in history</h3></div>
        <p v-if="!data.logins.length" class="home-empty">No sign-ins recorded.</p>
        <div class="table-wrap">
          <table v-if="data.logins.length" class="table">
            <thead><tr><th>When</th><th>Result</th><th>Device</th><th>Network address</th></tr></thead>
            <tbody><tr v-for="(l, i) in data.logins" :key="i">
              <td>{{ clock(l.at) }}</td>
              <td><span class="pill" :class="l.ok ? '' : 'danger'">{{ l.ok ? 'Signed in' : 'Failed' }}</span></td>
              <td>{{ l.device || '—' }}</td><td>{{ l.ip || '—' }}</td>
            </tr></tbody>
          </table>
        </div>
      </section>

      <!-- ===== devices ===== -->
      <section v-if="tab === 'sessions' && data.sessions" class="stack">
        <div class="card">
          <div class="card-head">
            <h3>Signed in now</h3>
            <button v-if="profile.can.revoke_sessions && data.sessions.open.length" class="btn btn-outline btn-sm" :disabled="busy"
                    @click="revoke(undefined, !isMe)">{{ isMe ? 'Sign out all other devices' : 'Sign out of every device' }}</button>
          </div>
          <p v-if="!data.sessions.open.length" class="home-empty">Not signed in anywhere.</p>
          <ul class="home-list">
            <li v-for="s in data.sessions.open" :key="s.id" class="with-icon">
              <Icon :name="s.device === 'Phone' ? 'phone' : 'device'" />
              <div>
                <b>{{ s.device }} · {{ s.browser }}</b> <span v-if="s.this_device" class="pill">This device</span>
                <p class="sub">Signed in {{ clock(s.started_at) }} · last seen {{ ago(s.last_seen_at).toLowerCase() }} · {{ s.ip || 'address unknown' }}</p>
              </div>
              <span class="right-col">
                <span class="pill" :class="statusClass(s.state)">{{ s.state_label }}</span>
                <button v-if="profile.can.revoke_sessions" class="link small" :disabled="busy" @click="revoke(s)">Sign out</button>
              </span>
            </li>
          </ul>
        </div>
        <div class="card">
          <div class="card-head"><h3>Recently ended</h3></div>
          <p v-if="!data.sessions.ended.length" class="home-empty">None.</p>
          <ul class="home-list">
            <li v-for="s in data.sessions.ended" :key="s.id">
              <div><b>{{ s.device }} · {{ s.browser }}</b><p class="sub">{{ clock(s.started_at) }} to {{ clock(s.ended_at) }}</p></div>
              <span class="muted small">{{ s.reason }}</span>
            </li>
          </ul>
        </div>
      </section>

      <!-- ===== employment ===== -->
      <section v-if="tab === 'employment' && data.employment" class="card">
        <div class="card-head"><h3>Employment</h3>
          <RouterLink v-if="profile.can.edit_employment" to="/people" class="link">Edit on the staff list</RouterLink></div>
        <p v-if="!data.employment.on_staff_list" class="home-empty">Not on the staff list.</p>
        <dl v-else class="facts">
          <dt>Staff number</dt><dd>{{ data.employment.number }}</dd>
          <dt>Job title</dt><dd>{{ data.employment.job_title || '—' }}</dd>
          <dt>Department</dt><dd>{{ data.employment.department || '—' }}</dd>
          <dt>Started</dt><dd>{{ data.employment.start_date ? fmtDay(data.employment.start_date) : '—' }}</dd>
          <dt>Status</dt><dd>{{ data.employment.status }}</dd>
          <dt>Leave this year</dt><dd>{{ data.employment.leave_taken }} of {{ data.employment.leave_days_per_year }} days taken · {{ data.employment.leave_left }} left</dd>
        </dl>
      </section>

      <!-- ===== pay and documents ===== -->
      <section v-if="tab === 'payroll' && data.payroll" class="split">
        <div class="card">
          <div class="card-head"><h3>Pay</h3></div>
          <p v-if="!data.payroll.on_staff_list" class="home-empty">Not on the staff list.</p>
          <dl v-else class="facts">
            <dt>Basic pay</dt><dd>{{ money(data.payroll.basic_ngwee) }} a month</dd>
            <dt>Allowances</dt><dd>{{ money(data.payroll.allowances_ngwee) }}</dd>
            <dt>Paid by</dt><dd>{{ data.payroll.pay_method }} {{ data.payroll.pay_account }}</dd>
            <dt>NAPSA</dt><dd>{{ data.payroll.napsa_number || '—' }}</dd>
            <dt>TPIN</dt><dd>{{ data.payroll.tpin || '—' }}</dd>
          </dl>
        </div>
        <div class="col">
          <div class="card">
            <div class="card-head"><h3>Payslips</h3></div>
            <p v-if="!data.payroll.payslips?.length" class="home-empty">No payslips yet.</p>
            <ul class="home-list">
              <li v-for="p in data.payroll.payslips" :key="p.period"><span>{{ p.period }} · {{ p.status }}</span><b class="num">{{ money(p.net_ngwee) }}</b></li>
            </ul>
          </div>
          <div class="card">
            <div class="card-head"><h3>Documents</h3></div>
            <p v-if="!data.payroll.documents?.length" class="home-empty">No documents filed.</p>
            <ul class="home-list">
              <li v-for="d in data.payroll.documents" :key="d.id"><span>{{ d.name }}</span><span class="muted small">{{ d.kind }}</span></li>
            </ul>
          </div>
        </div>
      </section>

      <!-- ===== security ===== -->
      <section v-if="tab === 'security'" class="stack">
        <div class="card">
          <div class="card-head"><h3>Email address</h3></div>
          <p v-if="emailMsg && isMe" class="ok">{{ emailMsg }}</p>
          <template v-if="isMe">
            <EmailChange :email="profile.email" :verified="profile.email_verified" @changed="load" />
            <template v-if="!profile.email_verified">
              <div class="row wrap">
                <button v-if="emailStep !== 'verify'" class="btn btn-primary btn-sm" :disabled="busy" @click="startVerify">Confirm this address</button>
              </div>
              <form v-if="emailStep === 'verify'" class="row" @submit.prevent="confirmVerify">
                <label class="sr-only" for="verify-code">Code from the email</label>
                <input id="verify-code" v-model="emailCode" class="input inline code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" placeholder="Code" />
                <button class="btn btn-primary btn-sm" :disabled="busy || emailCode.length !== 6">Confirm</button>
                <button type="button" class="link small" :disabled="busy" @click="startVerify">Send again</button>
              </form>
            </template>
          </template>
          <template v-else>
            <p class="muted">{{ profile.email }} <span class="pill" :class="profile.email_verified ? '' : 'warn'">{{ profile.email_verified ? 'Confirmed' : 'Not confirmed' }}</span></p>
            <template v-if="session.user.value?.role_id === 'owner'">
              <button v-if="!recoverForm.open" class="btn btn-outline btn-sm" @click="recoverForm.open = true">They lost access to this mailbox</button>
              <form v-else class="ask" @submit.prevent="recoverEmail">
                <p class="muted small">Only after you have checked who they are, in person or on a call you started. The new
                  address gets no codes or reset links until they confirm it; their sessions end and the old address is told.
                  {{ profile.role_id === 'owner' ? 'For an owner account the other owner must approve.' : '' }}</p>
                <label class="field">New email address
                  <input v-model="recoverForm.new_email" class="input" type="email" required /></label>
                <label class="field">How you checked who they are
                  <input v-model="recoverForm.identity_check" class="input" minlength="10" required
                         placeholder="e.g. Seen in person with their NRC" /></label>
                <label class="field">Reason
                  <input v-model="recoverForm.reason" class="input" minlength="5" required placeholder="e.g. Old mailbox closed" /></label>
                <div class="row"><button class="btn btn-primary btn-sm" :disabled="busy">Replace email address</button>
                  <button type="button" class="btn btn-ghost btn-sm" @click="recoverForm.open = false">Cancel</button></div>
              </form>
            </template>
          </template>
        </div>

        <div class="card">
          <div class="card-head"><h3>Two-step sign-in</h3>
            <span class="pill" :class="profile.two_step.enabled ? '' : profile.two_step.required ? 'danger' : 'neutral'">
              {{ profile.two_step.enabled ? 'On · email codes' : profile.two_step.required ? 'Required, not on' : 'Off' }}</span></div>
          <p class="muted">After the password, sign-in asks for a six-digit code sent to {{ isMe ? 'your' : 'their' }} confirmed
            email address.{{ profile.two_step.required ? ' Required for this account by the business.' : '' }}
            Protect that mailbox with its own two-step sign-in.</p>
          <template v-if="isMe">
            <p v-if="profile.two_step.app" class="muted small note">This account still uses the retired authenticator app.
              {{ profile.email_verified ? 'Switch to email codes now, or it switches at your next sign-in.' : 'Confirm your email address above to move to email codes.' }}</p>
            <div class="row wrap">
              <button v-if="profile.two_step.method !== 'email' || profile.two_step.app" class="btn btn-primary btn-sm"
                      :disabled="busy || !profile.email_verified" @click="useEmailCodes">Use email codes</button>
            </div>
            <p v-if="!profile.email_verified" class="muted small note">Confirm your email address above to turn on email codes.</p>
            <div v-if="recovery.length" class="recovery">
              <b>Recovery codes: write these down now</b>
              <p class="muted small">Each one signs you in once if your email cannot be reached. They are not shown again.</p>
              <ul><li v-for="c in recovery" :key="c"><code>{{ c }}</code></li></ul>
              <button class="btn btn-primary btn-sm" @click="recovery = []">I have written them down</button>
            </div>
            <form v-else-if="profile.two_step.enabled" class="row" @submit.prevent="newRecoveryCodes">
              <label class="sr-only" for="codes-pw">Your password</label>
              <input id="codes-pw" v-model="newCodesPw" class="input inline" type="password" placeholder="Your password" autocomplete="current-password" />
              <button class="btn btn-outline btn-sm" :disabled="busy || !newCodesPw">New recovery codes</button>
            </form>
          </template>
          <button v-else-if="profile.can.reset_two_step" class="btn btn-outline btn-sm" :disabled="busy"
                  @click="act('two-step/reset', undefined, 'Two-step sign-in reset. They set it up again at their next sign-in.')">Reset two-step sign-in</button>
          <p v-else-if="!isMe && profile.role_id === 'owner'" class="muted small">An owner's two-step reset needs the other owner's approval.</p>
        </div>

        <div class="card">
          <div class="card-head"><h3>Password</h3></div>
          <p class="muted">Changing the password signs out every other device.</p>
          <RouterLink v-if="isMe" to="/change-password" class="btn btn-outline btn-sm">Change password</RouterLink>
          <button v-else-if="profile.can.reset_password" class="btn btn-outline btn-sm" :disabled="busy" @click="resetPassword">Give a temporary password</button>
        </div>

        <SignInMethods v-if="isMe" />

        <div v-if="isMe && data.trusted" class="card">
          <div class="card-head"><h3>Trusted devices</h3>
            <span class="pill neutral">{{ data.trusted.devices.length }}</span></div>
          <p class="muted">{{ data.trusted.trust_days
            ? `A trusted device asks only for your password, not the emailed code, for up to ${data.trusted.trust_days} days. Tick "Trust this device" when you sign in on your own phone or computer. Never on a shared till.`
            : 'Your account always asks for the code. Owner and IT accounts cannot trust a device, and the owners can switch trusting off for everyone.' }}</p>
          <ul v-if="data.trusted.devices.length" class="plain">
            <li v-for="t in data.trusted.devices" :key="t.id" class="row between wrap">
              <span><b>{{ t.device }}</b>, {{ t.browser }}<br />
                <span class="muted small">Trusted {{ clock(t.created_at) }} · until {{ clock(t.expires_at) }}<template v-if="t.last_used_at"> · last used {{ clock(t.last_used_at) }}</template></span></span>
              <button class="btn btn-ghost btn-sm" :disabled="busy" @click="untrust(t.id)">Remove</button>
            </li>
          </ul>
          <button v-if="data.trusted.devices.length > 1" class="btn btn-outline btn-sm" :disabled="busy" @click="untrust()">Remove all</button>
          <p class="muted small note">Changing your password, or the "not me" link in a sign-in email, removes every trusted device.</p>
        </div>

        <div v-if="isMe && data.policy" class="card">
          <div class="card-head"><h3>Sign-in policy for everyone</h3></div>
          <form class="ask" @submit.prevent="savePolicy">
            <fieldset class="plainset">
              <legend>Who must use two-step sign-in</legend>
              <label class="choice-row"><input type="checkbox" checked disabled /> Owners and IT (always)</label>
              <label v-for="r in data.policy.optional_roles" :key="r" class="choice-row">
                <input v-model="policyForm.roles" type="checkbox" :value="r" :disabled="session.user.value?.role_id !== 'owner'" />
                {{ ROLE_NAMES[r] ?? r }}</label>
            </fieldset>
            <label class="field">Days a device may be trusted (0 switches trusting off; owners and IT never)
              <input v-model.number="policyForm.trust_days" class="input inline" type="number" min="0" max="7"
                     :disabled="session.user.value?.role_id !== 'owner'" /></label>
            <label class="field">Owners are emailed about
              <select v-model="policyForm.owner_alerts" class="input" :disabled="session.user.value?.role_id !== 'owner'">
                <option value="incidents">Only incidents: locked accounts, suspicious sign-ins, "not me" reports</option>
                <option value="privileged">Incidents, and new devices on owner, IT, manager and accountant accounts</option>
                <option value="all">Incidents, and a new device on any account</option>
              </select></label>
            <template v-if="session.user.value?.role_id === 'owner'">
              <input v-model="policyForm.password" class="input" type="password" placeholder="Your password, to confirm"
                     autocomplete="current-password" required />
              <button class="btn btn-primary btn-sm" :disabled="busy || !policyForm.password">Save the policy</button>
            </template>
            <p v-else class="muted small">Only an owner changes this.</p>
            <p v-if="policyMsg" class="ok">{{ policyMsg }}</p>
          </form>
        </div>

        <div v-if="data.sessions" class="card">
          <div class="card-head"><h3>Devices</h3><RouterLink :to="`${base}/sessions`">All devices</RouterLink></div>
          <p class="muted">{{ data.sessions.open.length }} signed in now.</p>
          <button v-if="profile.can.revoke_sessions && data.sessions.open.length > (isMe ? 1 : 0)" class="btn btn-outline btn-sm" :disabled="busy"
                  @click="revoke(undefined, !isMe)">{{ isMe ? 'Sign out all other devices' : 'Sign out of every device' }}</button>
          <p class="muted small note"><RouterLink :to="`${base}/logins`">Sign-in history</RouterLink><template v-if="isMe"> · <RouterLink to="/profile/notifications">Security notices</RouterLink></template></p>
        </div>
      </section>

      <!-- ===== my problem reports ===== -->
      <section v-if="tab === 'support' && isMe && data.tickets" class="card">
        <div class="card-head"><h3>Problem reports</h3>
          <button class="btn btn-primary btn-sm" @click="reporting = true">Report a problem</button>
        </div>
        <p v-if="!data.tickets.length" class="home-empty">You have not reported a problem.</p>
        <ul class="tickets">
          <li v-for="t in data.tickets" :key="t.id">
            <div class="t-head">
              <b>{{ t.number }}</b>
              <span class="muted small">{{ clock(t.created_at) }}<template v-if="t.module"> · {{ t.module }}</template></span>
            </div>
            <ol class="progress" :aria-label="`Progress: ${t.status}`">
              <li v-for="([s, l], i) in STEPS" :key="s" :class="{ done: i <= stepIndex(t.status), now: i === stepIndex(t.status) }">{{ l }}</li>
            </ol>
            <p class="sub">{{ t.description }}</p>
            <div v-if="t.screenshots?.length" class="t-shots">
              <a v-for="id in t.screenshots" :key="id" :href="shots[id]" target="_blank" rel="noopener">
                <img v-if="shots[id]" :src="shots[id]" alt="Picture sent with the report" />
              </a>
            </div>
            <p v-for="(n, k) in t.notes" :key="k" class="sub reply"><b>{{ n.by }}:</b> {{ n.note }}</p>
            <p v-if="t.resolution" class="sub reply"><b>Done:</b> {{ t.resolution }}</p>
          </li>
        </ul>
      </section>

      <!-- ===== notifications (my own) ===== -->
      <section v-if="tab === 'notifications' && isMe" class="split">
        <div class="card">
          <div class="card-head"><h3>Notices</h3><button v-if="data.notices?.some((n: Notice) => !n.read)" class="link" @click="readAll">Mark all read</button></div>
          <div class="filters">
            <button class="chip" :class="{ on: noticeView.only === 'all' }" @click="noticeView.only = 'all'; noticeView.show = 20">All</button>
            <button class="chip" :class="{ on: noticeView.only === 'unread' }" @click="noticeView.only = 'unread'; noticeView.show = 20">
              Unread ({{ (data.notices ?? []).filter((n: Notice) => !n.read).length }})</button>
          </div>
          <p v-if="!noticesShown.length" class="home-empty">{{ noticeView.only === 'unread' ? 'Nothing unread.' : 'No notices.' }}</p>
          <ul class="home-list">
            <li v-for="n in noticesShown" :key="n.id" :class="{ unread: !n.read }">
              <div>
                <b>{{ n.title }}</b>
                <p v-if="n.body" class="sub">{{ n.body }}</p>
              </div>
              <span class="right-col">
                <span class="muted small nowrap">{{ clock(n.at) }}</span>
                <RouterLink v-if="n.link" :to="n.link" class="small">Open</RouterLink>
              </span>
            </li>
          </ul>
          <button v-if="noticesTotal > noticeView.show" class="btn btn-ghost btn-sm" @click="noticeView.show += 20">
            Show more ({{ noticesTotal - noticeView.show }} older)</button>
        </div>
        <div class="card">
          <div class="card-head"><h3>What to tell me</h3></div>
          <p class="muted small">A sound for new notices can be switched on under <RouterLink :to="`${base}/preferences`">Preferences</RouterLink>.</p>
          <p class="muted small">Notices about your own account's security (a new device, a password change) always come. Going online and offline is never a notice; see the Team page for that.</p>
          <ul v-if="profile.preferences" class="prefs">
            <li v-for="(label, kind) in profile.preferences.labels" :key="kind">
              <label class="switch-row">
                <input type="checkbox" :checked="profile.preferences.notify[kind]" @change="savePrefs(kind as string, ($event.target as HTMLInputElement).checked)" />
                <span>{{ label }}</span>
              </label>
            </li>
          </ul>
        </div>
      </section>
      </div>
      </div>
    </template>
    <ReportProblem v-if="reporting" @close="afterReport" />
  </AppShell>
</template>

<style scoped>
/* My details (1.42.0): the completeness hint and the grouped editor. */
.complete { display: grid; grid-template-columns: 1fr auto; gap: .5rem 1rem; align-items: center; border-left: 4px solid var(--green); }
.complete p { margin: 0; font-size: .92rem; }
.complete .meter { grid-column: 1 / -1; height: 6px; border-radius: 99px; background: var(--leaf-soft); overflow: hidden; }
.complete .meter span { display: block; height: 100%; background: var(--green); border-radius: inherit; }
.editor { display: grid; gap: 1rem; }
.editor fieldset { border: 1px solid var(--line); border-radius: 12px; padding: .8rem 1rem 1rem; margin: 0; display: grid; gap: .6rem; }
.editor legend { display: inline-flex; align-items: center; gap: .4rem; padding: 0 .35rem; font-weight: 800; color: var(--green-deep); font-size: .95rem; }
.editor .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: .7rem; }
.editor .grid3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: .7rem; }
.editor .f { display: grid; gap: .3rem; font-size: .88rem; font-weight: 600; color: var(--ink); }
.editor .f.wide { grid-column: 1 / -1; }
.editor .f i { font-style: normal; font-weight: 500; color: var(--muted); font-size: .8rem; }
.editor .f .input { min-height: 44px; width: 100%; box-sizing: border-box; }
.editor .hint { margin: 0; font-size: .85rem; color: var(--muted); }
.editor .hint a { color: var(--green-deep); font-weight: 600; }
.editor-actions { display: flex; flex-wrap: wrap; gap: .6rem; position: sticky; bottom: 0; padding: .6rem 0 .2rem;
  background: linear-gradient(transparent, var(--paper) 35%); }
.editor-actions .btn { min-height: 46px; padding-inline: 1.4rem; }
@media (max-width: 560px) {
  .complete { grid-template-columns: 1fr; }
  .editor-actions .btn { flex: 1; }
}

.plain { list-style: none; margin: 0 0 0.8rem; padding: 0; display: grid; gap: 0.4rem; }
.plain li { padding: 0.45rem 0; border-bottom: 1px solid var(--line); margin-bottom: 0; }
.plainset { border: 0; margin: 0; padding: 0; display: grid; gap: 0.35rem; }
.plainset legend { font-weight: 600; margin-bottom: 0.3rem; padding: 0; }
.choice-row { display: flex; gap: 0.5rem; align-items: center; min-height: 32px; }
.choice-row input { width: 18px; height: 18px; }
.crumb { color: var(--muted); margin-bottom: .75rem; font-size: .9rem; }
.crumb a { color: var(--green-deep); font-weight: 700; text-decoration: none; }
.head { display: flex; gap: 1.25rem; align-items: flex-start; flex-wrap: wrap; }
.pic { display: grid; justify-items: center; gap: .35rem; }
.who { flex: 1 1 260px; display: grid; gap: .35rem; min-width: 0; }
.who h1 { font-size: 1.6rem; }
.job { color: var(--muted); font-weight: 600; }
.tags { display: flex; gap: .35rem; flex-wrap: wrap; }
.reason { color: var(--danger); font-weight: 600; font-size: .9rem; }
.acts { display: flex; gap: .5rem; flex-wrap: wrap; align-items: flex-start; }
.ask { display: grid; gap: .6rem; margin-top: .85rem; max-width: 640px; }
.temp { font-family: ui-monospace, monospace; font-size: 1.5rem; font-weight: 800; letter-spacing: .08em; color: var(--brown); }
.ok { margin: .85rem 0 0; color: var(--green-deep); font-weight: 700; }
/* Sections: wrapping groups on phones and tablets, a list down the side on
   wide screens. Never a strip that scrolls sideways. */
.pbody { display: grid; gap: 1rem; margin-top: 1.1rem; }
.pcontent { min-width: 0; }
.pnav { display: flex; flex-wrap: wrap; gap: .5rem 1rem; padding-bottom: .9rem; border-bottom: 1px solid var(--line); }
.pgroup { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; }
.pgroup-name { font-size: .72rem; font-weight: 800; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); margin-right: .15rem; }
.pnav a { padding: .45rem .8rem; border-radius: 999px; text-decoration: none; color: var(--ink); font-weight: 700; font-size: .9rem;
  border: 1px solid var(--line); min-height: 38px; display: inline-flex; align-items: center; }
.pnav a:hover { background: var(--leaf-soft); }
.pnav a.on { background: var(--green); color: var(--green-ink); border-color: var(--green); }
@media (min-width: 1100px) {
  .pbody { grid-template-columns: 220px minmax(0, 1fr); align-items: start; }
  .pnav { position: sticky; top: 1rem; flex-direction: column; flex-wrap: nowrap; gap: 1rem; border-bottom: 0; padding: 0; }
  .pgroup { flex-direction: column; align-items: stretch; gap: .15rem; }
  .pgroup-name { margin: 0 0 .2rem .8rem; }
  .pnav a { border: 0; border-radius: 10px; }
}
.pcontent .split { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 380px), 1fr)); align-items: start; }
.card-head .link { white-space: nowrap; }
.areas { list-style: none; margin: .6rem 0 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: .4rem; }
.areas li { display: flex; justify-content: space-between; padding: .5rem .7rem; border-radius: 10px; background: var(--leaf-soft); font-weight: 600; }
.quick { display: flex; flex-wrap: wrap; gap: .5rem; margin-top: 1rem; }
.choices { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: .6rem; margin-top: .8rem; }
.choice { position: relative; display: grid; gap: .2rem; padding: .75rem .9rem; border: 1.5px solid var(--line); border-radius: 12px; cursor: pointer; }
.choice.on { border-color: var(--green); box-shadow: 0 0 0 2px var(--green) inset; }
.choice input { position: absolute; opacity: 0; pointer-events: none; }
.choice:focus-within { outline: 2px solid var(--green); outline-offset: 2px; }
.choice small { color: var(--muted); }
.swatch { width: 36px; height: 22px; border-radius: 6px; border: 1px solid var(--line); }
.swatch.dark { background: linear-gradient(135deg, #0f2a18 50%, #2f9e44 50%); }
.swatch.light { background: linear-gradient(135deg, #ffffff 50%, #2f9e44 50%); }
.swatch.system { background: linear-gradient(135deg, #ffffff 50%, #0f2a18 50%); }
.field-row { display: flex; justify-content: space-between; align-items: center; gap: 1rem; flex-wrap: wrap; font-weight: 600; }
.filters { display: flex; flex-wrap: wrap; gap: .4rem; align-items: center; margin: .4rem 0 .9rem; }
.chip { min-height: 36px; padding: .3rem .8rem; border-radius: 999px; border: 1px solid var(--line); background: transparent; color: var(--ink); font-weight: 700; cursor: pointer; }
.chip.on { background: var(--green); color: var(--green-ink); border-color: var(--green); }
.grow { flex: 1 1 12rem; }
.day h4 { margin: .9rem 0 .4rem; font-size: .85rem; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
.timeline { list-style: none; margin: 0; padding: 0; border-left: 2px solid var(--line); }
.timeline li { position: relative; display: grid; grid-template-columns: 3.4rem minmax(0, 1fr); gap: .6rem; padding: .4rem 0 .4rem .9rem; }
.timeline li::before { content: ""; position: absolute; left: -6px; top: .75rem; width: 10px; height: 10px; border-radius: 50%; background: var(--muted); }
.timeline li.signin::before { background: #4c8bf5; }
.timeline li.money::before { background: var(--green); }
.timeline li.stock::before { background: var(--kraft); }
.timeline li.people::before { background: #b06ad6; }
.timeline .time { color: var(--muted); font-variant-numeric: tabular-nums; font-size: .88rem; }
.timeline div { min-width: 0; overflow-wrap: anywhere; }
.tickets { list-style: none; margin: 0; padding: 0; display: grid; gap: .9rem; }
.tickets > li { border: 1px solid var(--line); border-radius: 12px; padding: .8rem .9rem; display: grid; gap: .45rem; }
.t-head { display: flex; justify-content: space-between; gap: .6rem; flex-wrap: wrap; }
.progress { list-style: none; display: flex; gap: .3rem; margin: 0; padding: 0; flex-wrap: wrap; }
.progress li { flex: 1 1 5rem; text-align: center; font-size: .78rem; font-weight: 700; padding: .3rem .4rem; border-radius: 999px;
  background: var(--panel); color: var(--muted); border: 1px solid var(--line); }
.progress li.done { background: var(--leaf-soft); color: var(--green-deep); border-color: transparent; }
.progress li.now { background: var(--green); color: var(--green-ink); }
.t-shots { display: flex; gap: .5rem; flex-wrap: wrap; }
.t-shots img { width: 120px; height: 80px; object-fit: cover; border-radius: 8px; border: 1px solid var(--line); }
.facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: .55rem 1.25rem; margin: 0; }
.facts dt { color: var(--muted); font-weight: 600; }
.facts dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.note { margin-top: 1rem; }
.resp + .resp { margin-top: .8rem; }
.resp b { font-size: .88rem; color: var(--brown); }
.resp p { color: var(--muted); font-size: .9rem; }
.input.inline { width: auto; min-height: 40px; padding: .4rem .7rem; }
.input.code { width: 8.5rem; letter-spacing: .25em; font-weight: 800; }
.row.between { justify-content: space-between; margin-bottom: 1rem; }
.row.wrap { flex-wrap: wrap; }
.groups { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr)); gap: .85rem; margin-bottom: .85rem; }
.ticks { margin: 0; padding-left: 1.1rem; display: grid; gap: .3rem; }
.role-form { margin-top: .85rem; }
.link { border: 0; background: none; color: var(--green-deep); font-weight: 700; cursor: pointer; padding: 0; text-decoration: none; }
.right-col { display: grid; justify-items: end; gap: .25rem; }
.nowrap { white-space: nowrap; }
.setup { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 1.25rem; align-items: start; margin-top: .5rem; }
.setup img { border-radius: 10px; background: #fff; padding: 6px; }
.setup ol { margin: 0; padding-left: 1.2rem; display: grid; gap: .45rem; }
.setup form { grid-column: 2; }
.key { word-break: break-all; font-weight: 700; }
.recovery { background: var(--warn-soft); border-radius: 12px; padding: 1rem; display: grid; gap: .5rem; }
.recovery ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)); gap: .35rem; list-style: none; padding: 0; margin: 0; }
.recovery code { font-size: 1.05rem; font-weight: 800; }
.prefs { list-style: none; padding: 0; margin: .75rem 0 0; display: grid; gap: .6rem; }
.switch-row { display: flex; gap: .6rem; align-items: center; font-weight: 600; }
.switch-row input { width: 20px; height: 20px; accent-color: var(--green); }
li.unread b { color: var(--green-deep); }
.small-value { font-size: 1.3rem; }
.reply { border-left: 3px solid var(--leaf); padding-left: .6rem; margin-top: .35rem; }
.table-wrap { overflow-x: auto; }
@media (max-width: 640px) {
  .setup { grid-template-columns: 1fr; }
  .setup form { grid-column: 1; }
  .facts { grid-template-columns: 1fr; gap: .15rem; }
  .facts dd { margin-bottom: .55rem; }
  .who h1 { font-size: 1.35rem; }
}
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
