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
import { ApiError, PendingApproval, api, type DeviceSession, type Notice, type Profile, type Role } from '../services/api'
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

// ---- editable personal details (own account only) ----
const editing = ref(false)
const selfForm = reactive({
  name: '', phone: '', department: 'Owner',
})
function resetSelfForm() {
  selfForm.name = profile.value?.name ?? ''
  selfForm.phone = profile.value?.phone ?? ''
  selfForm.department = profile.value?.department === 'Management' ? 'Management' : 'Owner'
}
function startEditing() {
  if (!isMe.value) return
  resetSelfForm()
  editing.value = true
  notice.value = ''
}
function cancelEditing() {
  resetSelfForm()
  editing.value = false
}
watch(() => [profile.value?.id, route.query.edit], () => {
  resetSelfForm()
  editing.value = isMe.value && route.query.edit === '1'
}, { immediate: true })

async function saveMyProfile() {
  if (!isMe.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const saved = await api.put<Profile>('/profile/me', {
      name: selfForm.name.trim(), phone: selfForm.phone.trim(),
      ...(profile.value?.role_id === 'owner' ? { department: selfForm.department } : {}),
    })
    profile.value = saved
    if (session.user.value && session.user.value.id === saved.id) {
      session.update({ ...session.user.value, name: saved.name })
    }
    editing.value = false
    notice.value = 'Your profile details were saved.'
  } catch (e) {
    fail(e, 'Could not save your profile. Check the fields and try again.')
  } finally {
    busy.value = false
  }
}

const photoInput = ref<HTMLInputElement | null>(null)
const photoDialog = ref<HTMLDialogElement | null>(null)
const photoPreview = ref('')
async function viewPhoto() {
  const person = profile.value
  if (!person?.photo_id) return
  try {
    const src = await securedImage(`/profile/photo/${person.id}?v=${encodeURIComponent(person.photo_id)}`)
    if (profile.value?.id !== person.id || profile.value?.photo_id !== person.photo_id) return
    photoPreview.value = src
    photoDialog.value?.showModal()
  } catch (e) {
    fail(e, 'Could not open this photograph.')
  }
}
watch(() => [profile.value?.id, profile.value?.photo_id], () => {
  photoDialog.value?.close()
  photoPreview.value = ''
})
async function choosePhoto(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  busy.value = true
  try {
    const { photo_id } = await api.uploadPhoto(file)
    if (session.user.value) session.update({ ...session.user.value, photo_id })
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
    if (session.user.value) session.update({ ...session.user.value, photo_id: null })
    await load()
  } catch (e) {
    fail(e, 'Could not remove the photograph.')
  } finally {
    busy.value = false
  }
}

// ---- an owner or manager edits a colleague's details (works without email) ----
const other = reactive({ open: false, name: '', phone: '', username: '', employee_no: '' })
function startOther() {
  if (!profile.value) return
  Object.assign(other, { open: true, name: profile.value.name, phone: profile.value.phone || '',
    username: profile.value.username || '', employee_no: profile.value.sign_in_staff_no || '' })
  notice.value = ''
}
async function saveOther() {
  if (!profile.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    profile.value = await api.put<Profile>(`/team/${profile.value.id}/details`, {
      name: other.name.trim(), phone: other.phone.trim(), username: other.username.trim(), employee_no: other.employee_no.trim(),
    })
    other.open = false
    notice.value = `${profile.value.name}'s details were saved.`
  } catch (e) {
    fail(e, 'Could not save their details.')
  } finally {
    busy.value = false
  }
}
const otherPhotoInput = ref<HTMLInputElement | null>(null)
async function chooseOtherPhoto(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file || !profile.value) return
  busy.value = true
  try {
    await api.uploadPhoto(file, profile.value.id)
    await load()
    notice.value = 'Photograph saved.'
  } catch (e) {
    fail(e, 'Could not store the photograph.')
  } finally {
    busy.value = false
    if (otherPhotoInput.value) otherPhotoInput.value.value = ''
  }
}
async function removeOtherPhoto() {
  if (!profile.value || !window.confirm(`Remove ${profile.value.name}'s photograph?`)) return
  busy.value = true
  try {
    await api.del(`/team/${profile.value.id}/photo`)
    await load()
  } catch (e) {
    fail(e, 'Could not remove the photograph.')
  } finally {
    busy.value = false
  }
}

// ---- also works as: extra everyday roles (e.g. Cashier and Kitchen) ----
const extraPick = ref<string[]>([])
const extraChoices = computed(() => roles.value.filter((r) => !r.privileged && r.id !== 'owner' && r.id !== profile.value?.role_id))
async function saveExtraRoles() {
  if (!profile.value) return
  busy.value = true
  error.value = ''
  try {
    await api.put(`/admin/users/${profile.value.id}/extra-roles`, { role_ids: extraPick.value })
    notice.value = 'Saved. Their devices were signed out so the new permissions apply at once.'
    await load()
    await loadTab()
  } catch (e) {
    fail(e, 'Could not change their roles.')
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
  if (!profile.value || busy.value) return
  const target = profile.value
  const ownerRecovery = target.role_id === 'owner'
  if (ownerRecovery && !window.confirm(`Send a secure password reset link to ${target.name}'s registered email? Their password stays unchanged until they use the link.`)) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const r = await api.resetUserPassword(target.id)
    await load()
    if (r.temporary_password) tempPassword.value = r.temporary_password
    else if (ownerRecovery) notice.value = `Password reset link sent to ${r.sent_to}. ${target.name} can choose their own password using the email. Their current password and sessions remain unchanged until they complete the reset.`
    else notice.value = `A password ${r.sent ?? 'reset link'} was sent to ${r.sent_to}. ${target.name} can choose their own password using the email.`
  } catch (e) {
    fail(e, 'Could not send the password recovery request.')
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
async function renameTrusted(t: { id: string; name: string; device: string }) {
  const name = window.prompt('Name this device, e.g. "My office laptop"', t.name || t.device)?.trim()
  if (!name) return
  busy.value = true
  try {
    await api.post(`/auth/trusted/${t.id}/rename`, { name })
    data.value.trusted = await api.get('/auth/trusted')
  } catch (e) {
    fail(e, 'Could not rename the device.')
  } finally {
    busy.value = false
  }
}

// ---- management sign-in settings (1.49.0): owners change, IT can see ----
const MGMT_ROLES = ['owner', 'manager', 'accountant', 'analyst', 'it'] as const
const mgmtForm = ref({ trust_days: 30, lock_minutes: {} as Record<string, number>, fresh_minutes: 5 })
const mgmtMsg = ref('')
async function saveManagement() {
  busy.value = true
  mgmtMsg.value = ''
  try {
    // The server asks "Confirm that it is you" first if needed.
    data.value.mgmt = await api.put('/auth/policy/management', {
      trust_days: Number(mgmtForm.value.trust_days), lock_minutes: mgmtForm.value.lock_minutes,
      fresh_minutes: Number(mgmtForm.value.fresh_minutes),
    })
    mgmtMsg.value = 'Saved. A shorter trusted-device time applies at once to devices already trusted.'
  } catch (e) {
    fail(e, 'Could not save the management sign-in settings.')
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
      extraPick.value = (profile.value.extra_roles ?? []).map((r) => r.id)
      if (profile.value.can.change_role && !roles.value.length) roles.value = await api.roles()
    }
    if (t === 'logins') data.value.logins = await api.get(`/team/${id}/logins`)
    if (t === 'sessions' || (t === 'security' && tabs.value.includes('sessions'))) data.value.sessions = await api.get(`/team/${id}/sessions`)
    else if (t === 'security') delete data.value.sessions
    if (t === 'security' && isMe.value) {
      data.value.trusted = await api.get('/auth/trusted')
      const myRole = session.user.value?.role_id
      if (myRole === 'owner' || myRole === 'it') {
        data.value.policy = await api.get('/auth/policy')
        policyForm.value = { roles: [...data.value.policy.two_step_roles], trust_days: data.value.policy.trust_days,
                             owner_alerts: data.value.policy.owner_alerts, password: '' }
        data.value.mgmt = await api.get('/auth/policy/management')
        mgmtForm.value = { trust_days: data.value.mgmt.trust_days, lock_minutes: { ...data.value.mgmt.lock_minutes },
                           fresh_minutes: data.value.mgmt.fresh_minutes }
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
  if (!profile.value || profile.value.id !== (userId.value || session.user.value?.id)) {
    data.value = {}
    await load()
  }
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
          <b>{{ session.user.value?.role_label }} accounts sign in with email and a code</b>
          <span>Confirm your email address and turn on email codes below. The rest of the system opens once they are on.</span>
        </div>
      </section>

      <section class="card head">
        <div class="pic">
          <Avatar :user-id="profile.id" :name="profile.name" :photo-id="profile.photo_id" :size="88"
                  :status="profile.presence.status" :suspended="profile.account.code === 'suspended' || profile.account.code === 'archived'" />
          <button v-if="profile.photo_id" type="button" class="link small" @click="viewPhoto">View photo</button>
          <template v-if="isMe">
            <input ref="photoInput" type="file" accept="image/jpeg,image/png,image/webp" class="sr" @change="choosePhoto" />
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="photoInput?.click()"><Icon name="camera" :size="16" /> {{ profile.photo_id ? 'Change' : 'Add photo' }}</button>
            <button v-if="profile.photo_id" class="link small" :disabled="busy" @click="removePhoto">Remove</button>
          </template>
          <template v-else-if="profile.can.edit_details">
            <input ref="otherPhotoInput" type="file" accept="image/jpeg,image/png,image/webp" capture="user" class="sr" @change="chooseOtherPhoto" />
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="otherPhotoInput?.click()"><Icon name="camera" :size="16" /> {{ profile.photo_id ? 'Change photo' : 'Add photo' }}</button>
            <button v-if="profile.photo_id" class="link small" :disabled="busy" @click="removeOtherPhoto">Remove</button>
          </template>
        </div>
        <div class="who">
          <h1>{{ profile.name }}</h1>
          <p class="job">{{ profile.job_title }}<template v-if="profile.job_title !== profile.role_label"> · {{ profile.role_label }}</template><template v-if="profile.department"> · {{ profile.department }}</template><template v-if="profile.extra_roles?.length"> · also {{ profile.extra_roles.map((r) => r.label).join(', ') }}</template></p>
          <button v-if="isMe && !editing" class="btn btn-outline btn-sm profile-hero-edit" type="button" @click="startEditing"><Icon name="user" :size="16" /> Edit my profile</button>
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
        <div v-if="!isMe" class="acts">
          <button v-if="profile.can.edit_details && !other.open" class="btn btn-primary btn-sm" :disabled="busy" @click="startOther"><Icon name="user" :size="16" /> Edit details</button>
          <button v-if="profile.can.reset_password" class="btn btn-outline btn-sm" :disabled="busy" @click="resetPassword">{{ profile.role_id === 'owner' ? 'Send password reset email' : 'Reset password' }}</button>
          <button v-if="profile.can.suspend" class="btn btn-danger btn-sm" :disabled="busy" @click="asking = 'suspend'">Suspend</button>
          <button v-if="profile.can.restore" class="btn btn-primary btn-sm" :disabled="busy" @click="act('restore', undefined, 'Access restored.')">Restore access</button>
          <button v-if="profile.can.archive" class="btn btn-ghost btn-sm" :disabled="busy" @click="asking = 'archive'">Remove account</button>
        </div>
      </section>

      <form v-if="asking" class="card ask" @submit.prevent="act(asking, { reason }, asking === 'suspend' ? 'Suspended. Their devices were signed out.' : 'Archived.')">
        <b>{{ asking === 'suspend' ? `Suspend ${profile.name}` : `Remove ${profile.name} from the team` }}</b>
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

      <form v-if="other.open && !isMe" class="card profile-edit" :aria-label="`Edit ${profile.name}'s details`" @submit.prevent="saveOther">
        <h4>Edit {{ profile.name }}'s details</h4>
        <p class="muted small">No email is needed. Someone without email signs in with their username or staff number on an approved till.</p>
        <div class="profile-fields">
          <label class="profile-field"><span>Full name <b aria-hidden="true">*</b></span>
            <input v-model="other.name" class="input" type="text" minlength="2" maxlength="80" required />
          </label>
          <label class="profile-field"><span>Phone number</span>
            <input v-model="other.phone" class="input" type="tel" inputmode="tel" maxlength="24" placeholder="+260 977 000 000" />
          </label>
          <label class="profile-field"><span>Username (for sign-in)</span>
            <input v-model="other.username" class="input" type="text" maxlength="40" autocomplete="off" placeholder="e.g. maria.m" />
          </label>
          <label class="profile-field"><span>Staff number (for sign-in)</span>
            <input v-model="other.employee_no" class="input" type="text" maxlength="20" autocomplete="off" placeholder="e.g. GB014" />
          </label>
        </div>
        <p class="muted small">Role is changed under Roles &amp; permissions. Email, if they have one, is changed under Users.</p>
        <div class="profile-form-actions">
          <button class="btn btn-primary" type="submit" :disabled="busy || other.name.trim().length < 2">{{ busy ? 'Saving…' : 'Save details' }}</button>
          <button class="btn btn-ghost" type="button" :disabled="busy" @click="other.open = false">Cancel</button>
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
      <section v-if="tab === 'overview'" class="split">
        <div class="card">
          <div class="card-head"><h3>Personal &amp; account details</h3>
            <button v-if="isMe && !editing" class="btn btn-primary btn-sm" type="button" @click="startEditing"><Icon name="user" :size="16" /> Edit my details</button>
          </div>
          <p v-if="isMe" class="muted small profile-guide">Update your name and phone below. Owners can also choose their department. Role and business permissions are managed separately.</p>
          <dl class="facts">
            <dt>Staff number</dt><dd>{{ profile.employee_number || 'Not on the staff list' }}</dd>
            <dt>Job title</dt><dd>{{ profile.job_title }}</dd>
            <dt>Role</dt><dd>{{ profile.role_label }}</dd>
            <dt>Department</dt><dd>{{ profile.department || '—' }}</dd>
            <dt>Email</dt><dd>{{ profile.email }}</dd>
            <dt>Phone</dt>
            <dd>{{ profile.phone || 'Not added' }}</dd>

            <dt>Employment</dt><dd>{{ profile.employment_status }}<template v-if="profile.start_date"> since {{ new Date(profile.start_date).toLocaleDateString('en-ZM', { day: 'numeric', month: 'short', year: 'numeric' }) }}</template></dd>
            <dt>Account</dt><dd>{{ profile.account.label }}</dd>
            <dt>Online</dt><dd>{{ profile.presence.label }} · {{ profile.presence.status === 'online' ? 'active now' : `last active ${ago(profile.presence.last_active).toLowerCase()}` }}</dd>
            <dt>Current shift</dt>
            <dd>
              <template v-if="profile.duty.on_duty">Clocked in at {{ fmtTime(profile.duty.since) }}</template>
              <template v-else-if="profile.duty.on_leave">On approved leave</template>
              <template v-else>Not clocked in</template>
              <template v-if="profile.duty.till_open"> · till open since {{ fmtTime(profile.duty.till_since) }}</template>
            </dd>
            <dt>Account made</dt><dd>{{ profile.created_at ? clock(profile.created_at) : '—' }}<template v-if="profile.created_by"> by {{ profile.created_by }}</template></dd>
          </dl>
          <form v-if="isMe && editing" class="profile-edit" aria-label="Edit my personal details" @submit.prevent="saveMyProfile">
            <h4>Edit your details</h4>
            <p class="muted small">The changes will appear on your profile after saving. Your role and payroll details cannot be edited here.</p>
            <div class="profile-fields">
              <label class="profile-field"><span>Full name <b aria-hidden="true">*</b></span>
                <input v-model="selfForm.name" class="input" type="text" autocomplete="name" minlength="2" maxlength="80" required placeholder="Enter your full name" />
              </label>
              <label class="profile-field"><span>Phone number</span>
                <input v-model="selfForm.phone" class="input" type="tel" autocomplete="tel" inputmode="tel" maxlength="24" placeholder="+260 977 000 000" />
              </label>
              <label v-if="profile.role_id === 'owner'" class="profile-field"><span>Department</span>
                <select v-model="selfForm.department" class="input">
                  <option value="Owner">Owner</option>
                  <option value="Management">Management</option>
                </select>
              </label>
            </div>
            <div class="profile-form-actions">
              <button class="btn btn-primary" type="submit" :disabled="busy || !selfForm.name.trim()">{{ busy ? 'Saving…' : 'Save my details' }}</button>
              <button class="btn btn-ghost" type="button" :disabled="busy" @click="cancelEditing">Cancel</button>
            </div>
          </form>
          <p v-if="isMe" class="muted small note">To change your email or password, use the Security section. Role, staff number, employment and pay remain managed through authorised business workflows.</p>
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
          <p class="muted small">Your phone number and photograph are on the <RouterLink :to="`${base}/overview?edit=1`">Overview</RouterLink>;
            your password, email and two-step sign-in under <RouterLink :to="`${base}/security`">Security</RouterLink>.
            Your name, role, pay and staff number are changed by an owner or manager.</p>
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
        <div v-if="profile.can.change_role && profile.role_id !== 'owner'" class="card">
          <div class="card-head"><h3>Also works as</h3></div>
          <p class="muted small">For someone who covers more than one job, e.g. a cashier who also works in the kitchen. They get the permissions of every role ticked here, as well as their main role. Owner, IT and accounts roles are given only as a main role.</p>
          <div class="extra-roles">
            <label v-for="r in extraChoices" :key="r.id" class="choice-row">
              <input v-model="extraPick" type="checkbox" :value="r.id" /> {{ r.label }}
            </label>
            <p v-if="!extraChoices.length" class="muted small">No other everyday roles to add.</p>
          </div>
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="saveExtraRoles">Save roles</button>
        </div>
        <p v-else-if="profile.extra_roles?.length" class="muted">Also works as: {{ profile.extra_roles.map((r) => r.label).join(', ') }}</p>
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
            <thead><tr><th>Staff member</th><th>When</th><th>Result</th><th>Device</th><th>Network address</th></tr></thead>
            <tbody><tr v-for="(l, i) in data.logins" :key="i">
              <td>{{ profile.name }}</td>
              <td>{{ clock(l.at) }}</td>
              <td><span class="pill" :class="l.ok ? '' : 'danger'">{{ l.ok ? 'Signed in' : 'Failed sign-in' }}</span></td>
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
                <b>{{ profile.name }} · {{ s.device }} · {{ s.browser }}</b> <span v-if="s.this_device" class="pill">This device</span>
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
              <div><b>{{ profile.name }} · {{ s.device }} · {{ s.browser }}</b><p class="sub">Signed in {{ clock(s.started_at) }} · session ended {{ clock(s.ended_at) }} · {{ s.ip || 'address unknown' }}</p></div>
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
          <button v-else-if="profile.can.reset_password" class="btn btn-outline btn-sm" :disabled="busy" @click="resetPassword">{{ profile.role_id === 'owner' ? 'Send password reset email' : 'Reset password' }}</button>
        </div>

        <div v-if="isMe" id="quick-sign-in"><SignInMethods /></div>

        <div v-if="isMe && data.trusted" class="card">
          <div class="card-head"><h3>My trusted devices</h3>
            <span class="pill neutral">{{ data.trusted.devices.length }}</span></div>
          <p class="muted">{{ data.trusted.trust_days
            ? `On a trusted device you type your password but are not asked for an email code, for up to ${data.trusted.trust_days} days. Tick "Trust this device" when you sign in on your own phone or computer, never on a shared or public device.`
            : 'Trusting a device is switched off for your account, so the emailed code is always asked for.' }}</p>
          <ul v-if="data.trusted.devices.length" class="plain">
            <li v-for="t in data.trusted.devices" :key="t.id" class="row between wrap">
              <span><b>{{ t.name || t.device }}</b><template v-if="t.name"> · {{ t.device }}</template>, {{ t.browser }}<br />
                <span class="muted small">Trusted {{ clock(t.created_at) }} · {{ t.days_left }} {{ t.days_left === 1 ? 'day' : 'days' }} left<template v-if="t.last_used_at"> · last used {{ clock(t.last_used_at) }}</template></span></span>
              <span class="row">
                <button class="btn btn-ghost btn-sm" :disabled="busy" @click="renameTrusted(t)">Rename</button>
                <button class="btn btn-ghost btn-sm" :disabled="busy" @click="untrust(t.id)">Remove trust</button>
              </span>
            </li>
          </ul>
          <button v-if="data.trusted.devices.length > 1" class="btn btn-outline btn-sm" :disabled="busy" @click="untrust()">Remove trust from all devices</button>
          <p class="muted small note">Trust ends by itself if your password, email address or role changes, or your account is suspended.
            To sign a device out now, use Devices below. <RouterLink to="/help/sign-in">How this works</RouterLink></p>
        </div>

        <div v-if="isMe && ['owner', 'manager', 'accountant', 'analyst', 'it'].includes(profile.role_id)" class="card">
          <div class="card-head"><h3>Screen lock</h3></div>
          <p class="muted">If you leave your screen alone, it locks instead of signing you out, and your work stays open.
            You are warned a minute before. Unlock with quick sign-in or your password. After 12 hours without use you
            sign in again. Lock it yourself any time from your name in the top bar → Lock screen.</p>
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
            <label class="field">Days a cashier or kitchen device may be trusted (0 switches it off; management uses the setting below)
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

        <div v-if="isMe && data.mgmt" class="card">
          <div class="card-head"><h3>Management sign-in settings</h3></div>
          <p class="muted">For owners, managers, accountants, business analysts and IT. Cashier and kitchen sign-in is not affected.</p>
          <form class="ask" @submit.prevent="saveManagement">
            <label class="field">How long a device may be trusted
              <select v-model.number="mgmtForm.trust_days" class="input" :disabled="session.user.value?.role_id !== 'owner'">
                <option v-for="d in data.mgmt.trust_choices" :key="d" :value="d">{{ d === 0 ? 'Off: always ask for the code' : `${d} ${d === 1 ? 'day' : 'days'}` }}</option>
              </select></label>
            <fieldset class="plainset">
              <legend>Lock the screen after this many idle minutes</legend>
              <label v-for="r in MGMT_ROLES" :key="r" class="choice-row">{{ ROLE_NAMES[r] ?? r }}
                <input v-model.number="mgmtForm.lock_minutes[r]" class="input inline" type="number" :min="data.mgmt.lock_range[0]"
                       :max="data.mgmt.lock_range[1]" :disabled="session.user.value?.role_id !== 'owner'" /></label>
            </fieldset>
            <label class="field">"Confirm that it is you" lasts (minutes)
              <input v-model.number="mgmtForm.fresh_minutes" class="input inline" type="number" :min="data.mgmt.fresh_range[0]"
                     :max="data.mgmt.fresh_range[1]" :disabled="session.user.value?.role_id !== 'owner'" /></label>
            <button v-if="session.user.value?.role_id === 'owner'" class="btn btn-primary btn-sm" :disabled="busy">Save</button>
            <p v-else class="muted small">Only an owner changes this.</p>
            <p v-if="mgmtMsg" class="ok">{{ mgmtMsg }}</p>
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
    <dialog ref="photoDialog" class="photo-dialog" aria-label="Profile photograph" @click.self="photoDialog?.close()">
      <div class="photo-dialog-content">
        <button type="button" class="btn btn-outline btn-sm" autofocus @click="photoDialog?.close()">Close</button>
        <img v-if="photoPreview" :src="photoPreview" :alt="profile?.name || 'Profile photograph'" />
      </div>
    </dialog>
  </AppShell>
</template>

<style scoped>
.photo-dialog { width: min(90vw, 540px); max-height: 90vh; padding: 1rem; border: 1px solid var(--line); border-radius: 16px; background: var(--paper); color: var(--ink); }
.photo-dialog::backdrop { background: rgba(0,0,0,.65); }
.photo-dialog-content { display: grid; gap: .75rem; justify-items: end; }
.photo-dialog img { width: 100%; max-height: 72vh; object-fit: contain; }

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
.profile-hero-edit { justify-self: start; }
.profile-guide { margin: .25rem 0 .9rem; }
.profile-edit { margin-top: 1.1rem; border-top: 1px solid var(--line); padding-top: 1rem; display: grid; gap: .8rem; }
.profile-edit h4 { margin: 0; font-size: 1.05rem; color: var(--ink); }
.profile-edit p { margin: 0; }
.profile-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap: .85rem; }
.profile-field { display: grid; gap: .35rem; min-width: 0; font-weight: 650; font-size: .88rem; color: var(--ink); }
.profile-field .input { width: 100%; min-width: 0; }
.profile-form-actions { display: flex; gap: .55rem; flex-wrap: wrap; }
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
.extra-roles { display: flex; flex-wrap: wrap; gap: .4rem 1.2rem; margin: .6rem 0 .8rem; }
</style>
