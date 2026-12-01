<!--
  Owner approvals: actions that need both owners.

  A request shows what will happen exactly as it was asked. The owner who
  asked can cancel it; the other owner approves or rejects it. Nobody
  approves their own request, and an expired one can never run. Anyone who
  is not an owner sees only their own requests here.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import { ApiError, api } from '../services/api'
import { session } from '../stores/session'

interface Request {
  id: string; created_at: string; expires_at: string; action: string; label: string; summary: string; reason: string
  requested_by: string; approvals_needed: number; approved_by: string[]; status: string; decided_by: string | null
  decided_at: string | null; result: string; can_approve: boolean; can_cancel: boolean
}

const items = ref<Request[]>([])
const error = ref('')
const note = ref('')
const busy = ref(false)
const rejecting = reactive({ id: '', reason: '' })
const isOwner = computed(() => session.user.value?.role_id === 'owner')
const waiting = computed(() => items.value.filter((r) => r.status === 'waiting'))
const allDecided = ref(false)
const decidedAll = computed(() => items.value.filter((r) => r.status !== 'waiting'))
const decided = computed(() => (allDecided.value ? decidedAll.value : decidedAll.value.slice(0, 25)))

const STATUS: Record<string, string> = {
  waiting: 'Waiting', done: 'Approved and done', rejected: 'Rejected', cancelled: 'Cancelled',
  expired: 'Expired', failed: 'Approved, but could not be done',
}
const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''

async function load() {
  error.value = ''
  try {
    items.value = await api.get<Request[]>('/owner/requests')
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the requests.'
  }
}

async function act(r: Request, action: 'approve' | 'cancel') {
  busy.value = true
  error.value = ''
  try {
    const out = await api.post<Request>(`/owner/requests/${r.id}/${action}`)
    note.value = out.status === 'done' ? `Done: ${out.result}`
      : out.status === 'failed' ? `Approved, but it could not be done: ${out.result}`
        : out.status === 'waiting' ? 'Your approval is recorded. It now waits for the other owner.'
          : `Request ${out.status}.`
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'That did not go through.'
  } finally {
    busy.value = false
  }
}

async function reject() {
  busy.value = true
  error.value = ''
  try {
    await api.post(`/owner/requests/${rejecting.id}/reject`, { reason: rejecting.reason })
    Object.assign(rejecting, { id: '', reason: '' })
    note.value = 'Rejected. Nothing was changed.'
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not reject it.'
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <AppShell>
    <PageHead
      title="Owner approvals"
      :lead="isOwner
        ? 'Actions serious enough to need both owners. The other owner asked; you decide.'
        : 'Your requests that are waiting for the owners.'"
    />
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>

    <section class="card">
      <h3>Waiting</h3>
      <div v-if="!waiting.length" class="empty">Nothing waiting.</div>
      <ul class="rows">
        <li v-for="r in waiting" :key="r.id">
          <div class="what">
            <span><b>{{ r.label }}</b></span>
            <span>{{ r.summary }}</span>
            <span class="muted small">
              Asked by {{ r.requested_by }} on {{ when(r.created_at) }} · needs {{ r.approvals_needed }}
              owner{{ r.approvals_needed === 1 ? '' : 's' }}<template v-if="r.approved_by.length"> · approved so far by {{ r.approved_by.join(', ') }}</template>
              · expires {{ when(r.expires_at) }}
            </span>
          </div>
          <div class="row">
            <template v-if="r.can_approve">
              <button class="btn-primary btn-small" :disabled="busy" @click="act(r, 'approve')">Approve</button>
              <button class="btn-quiet btn-small" @click="Object.assign(rejecting, { id: r.id, reason: '' })">Reject</button>
            </template>
            <button v-if="r.can_cancel" class="btn-quiet btn-small" :disabled="busy" @click="act(r, 'cancel')">Cancel my request</button>
            <span v-if="!r.can_approve && !r.can_cancel" class="muted small">Waiting for the other owner</span>
          </div>
          <div v-if="rejecting.id === r.id" class="decide">
            <label class="field grow">Why<input v-model="rejecting.reason" type="text" maxlength="300" /></label>
            <button class="btn-primary btn-small" :disabled="busy || rejecting.reason.trim().length < 5" @click="reject">Reject</button>
            <button class="btn-quiet btn-small" @click="rejecting.id = ''">Cancel</button>
          </div>
        </li>
      </ul>
    </section>

    <section class="card">
      <h3>Decided</h3>
      <div v-if="!decided.length" class="empty">Nothing yet.</div>
      <ul class="rows">
        <li v-for="r in decided" :key="r.id">
          <div class="what">
            <span><b>{{ r.label }}</b> · {{ r.summary }}</span>
            <span class="muted small">
              Asked by {{ r.requested_by }} {{ when(r.created_at) }}<template v-if="r.decided_by"> · {{ r.decided_by }} {{ when(r.decided_at) }}</template>
            </span>
            <span v-if="r.result" class="muted small">{{ r.result }}</span>
          </div>
          <span class="pill" :class="{ neutral: r.status !== 'done', warn: r.status === 'failed' }">{{ STATUS[r.status] ?? r.status }}</span>
        </li>
      </ul>
      <button v-if="!allDecided && decidedAll.length > 25" class="btn-quiet btn-small more" @click="allDecided = true">
        Show all {{ decidedAll.length }}
      </button>
    </section>
  </AppShell>
</template>

<style scoped>
.card { margin-bottom: 1.1rem; }
.card h3 { margin: 0 0 .8rem; }
.rows { list-style: none; margin: 0; padding: 0; display: grid; gap: .7rem; }
.rows > li { display: flex; flex-wrap: wrap; gap: .5rem 1rem; align-items: center; justify-content: space-between; border-top: 1px solid var(--line); padding-top: .7rem; }
.rows > li:first-child { border-top: 0; padding-top: 0; }
.what { display: grid; gap: .15rem; min-width: 0; flex: 1 1 300px; overflow-wrap: anywhere; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; }
.decide { flex-basis: 100%; display: flex; gap: .6rem; flex-wrap: wrap; align-items: flex-end; }
.decide .grow { flex: 1 1 240px; }
.small { font-size: .85rem; }
.more { margin-top: .8rem; }
</style>
