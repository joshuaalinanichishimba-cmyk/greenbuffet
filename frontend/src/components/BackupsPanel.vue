<!--
  Backups & recovery (1.46.0). Owners take and check backups; IT sees status.
  Every status here comes from a record of something that actually happened;
  Render's own recovery is described, not claimed, because this server cannot
  see it.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { api, ApiError, authHeaders } from '../services/api'

interface Rec {
  id: string; reference: string; kind: string; status: string; by: string; started_at: string; finished_at: string | null
  app_version: string; schema_head: string; size_bytes: number; sha256: string; tables: number; rows: number
  destination: string; note: string; failure: string; verified_at: string | null; verified_by: string
}
interface Summary {
  state: string; words: string; last: Rec | null; last_attempt: Rec | null; last_verified: Rec | null
  failed_recent: number; history: Rec[]; schedule: { automatic: boolean; why: string }
  layers: { name: string; state: string; detail: string }[]; coverage: string[]
  objectives: { rpo: string; rto: string }; risks: string[]; may_take: boolean
}
const s = ref<Summary | null>(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const form = reactive({ open: false, password: '', passphrase: '', again: '', note: '', kind: 'manual' })
const check = reactive({ id: '', passphrase: '', file: null as File | null })

const STATE: Record<string, string> = {
  operational: 'Checked and readable', verification_required: 'Backup verification required',
  backup_overdue: 'Backup overdue', action_required: 'Action required', unknown: 'Status unknown',
  failed: 'Backup failed',
}
const REC: Record<string, string> = {
  running: 'Being made', created: 'Backup created (not yet checked)', verified: 'Integrity verified',
  restore_tested: 'Restored in testing', failed: 'Backup failed',
}
const tone = (st: string) => (st === 'operational' || st === 'verified' || st === 'restore_tested' ? 'good'
  : st === 'unknown' || st === 'created' || st === 'verification_required' ? 'warn' : 'bad')
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-GB', { timeZone: 'Africa/Lusaka', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—')
const mb = (n: number) => `${(n / 1048576).toFixed(1)} MB`
const strength = computed(() => (form.passphrase.length >= 12 ? '' : 'At least 12 characters; a short sentence works well.'))

async function load() {
  try { s.value = await api.get<Summary>('/it/backups'); error.value = '' } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load backups.'
  }
}

async function take() {
  if (form.passphrase !== form.again) { error.value = 'The two passphrases are different.'; return }
  busy.value = true
  error.value = ''
  notice.value = 'Making the backup… keep this page open.'
  try {
    const body = new FormData()
    body.append('password', form.password)
    body.append('passphrase', form.passphrase)
    body.append('passphrase_again', form.again)
    body.append('note', form.note)
    body.append('kind', form.kind)
    const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
    const r = await fetch(`${base}/it/backups`, { method: 'POST', body, headers: authHeaders() })
    if (!r.ok) {
      const detail = await r.json().catch(() => ({ detail: 'The backup failed.' }))
      throw new Error(typeof detail.detail === 'string' ? detail.detail : 'The backup failed.')
    }
    const ref = r.headers.get('X-Backup-Reference') || 'backup'
    const url = URL.createObjectURL(await r.blob())
    const a = document.createElement('a')
    a.href = url
    a.download = `${ref}.gbbak`
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
    notice.value = `${ref} saved to this device. Keep a second copy somewhere else (a USB stick or your own cloud), and keep the passphrase apart from the file: without it nobody can open the backup, including us. Then check it below.`
    Object.assign(form, { open: false, password: '', passphrase: '', again: '', note: '' })
    await load()
  } catch (e) {
    notice.value = ''
    error.value = e instanceof Error ? e.message : 'The backup failed.'
    await load()
  } finally {
    busy.value = false
  }
}

async function verify(rec: Rec) {
  if (!check.file) { error.value = 'Choose the backup file you saved.'; return }
  busy.value = true
  error.value = ''
  try {
    const body = new FormData()
    body.append('file', check.file)
    body.append('passphrase', check.passphrase)
    const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
    const r = await fetch(`${base}/it/backups/${rec.id}/verify`, { method: 'POST', body, headers: authHeaders() })
    const out = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(typeof out.detail === 'string' ? out.detail : 'The check failed.')
    notice.value = `${rec.reference} checked: the file is the one made, opens with the passphrase, and all ${out.tables} tables (${out.rows} rows) match. Only a restore into a separate database proves it loads.`
    Object.assign(check, { id: '', passphrase: '', file: null })
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'The check failed.'
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <p v-if="error" class="error" role="alert">{{ error }}</p>
  <p v-if="notice" class="ok" role="status">{{ notice }}</p>
  <template v-if="s">
    <section class="card bk-head" :class="tone(s.state)">
      <div>
        <b class="state">{{ STATE[s.state] ?? s.state }}</b>
        <p>{{ s.words }}</p>
        <p class="muted small">
          Last backup: {{ s.last ? `${s.last.reference}, ${when(s.last.finished_at)}` : 'none' }} ·
          Last checked: {{ s.last_verified ? `${s.last_verified.reference}, ${when(s.last_verified.verified_at)}` : 'none' }} ·
          Restore test of a live backup: none recorded<template v-if="s.failed_recent"> · {{ s.failed_recent }} failed recently</template>
        </p>
      </div>
      <button v-if="s.may_take && !form.open" class="btn-primary" :disabled="busy" @click="form.open = true">Create backup now</button>
      <p v-else-if="!s.may_take" class="muted small">Only an owner can take or check a backup: it contains every record, pay included.</p>
    </section>

    <section v-if="form.open" class="card">
      <h3>Create backup now</h3>
      <ul class="small">
        <li><b>What:</b> the whole database, every table, including uploaded files kept in it.</li>
        <li><b>Where it goes:</b> downloaded to this device, encrypted. Nothing is kept on the server.</li>
        <li><b>Effect:</b> read-only; takes seconds to a minute; the till keeps working.</li>
        <li><b>Not included:</b> sales still waiting on a till that has not reached the server; hosting secrets.</li>
      </ul>
      <div class="grid2">
        <label class="field">Your password (to confirm)<input v-model="form.password" type="password" autocomplete="current-password" /></label>
        <label class="field">Reason or note<input v-model="form.note" type="text" maxlength="300" placeholder="e.g. weekly backup" /></label>
        <label class="field">Backup passphrase<input v-model="form.passphrase" type="password" autocomplete="new-password" />
          <small class="muted">{{ strength || 'Write it down and keep it apart from the file.' }}</small></label>
        <label class="field">Passphrase again<input v-model="form.again" type="password" autocomplete="new-password" /></label>
        <label class="field">Kind
          <select v-model="form.kind"><option value="manual">Routine</option><option value="before_maintenance">Before a big change</option></select>
        </label>
      </div>
      <div class="row">
        <button class="btn-primary" :disabled="busy || !form.password || form.passphrase.length < 12 || form.passphrase !== form.again" @click="take">{{ busy ? 'Making the backup…' : 'Make and download' }}</button>
        <button class="btn-quiet" :disabled="busy" @click="form.open = false">Cancel</button>
      </div>
    </section>

    <section class="card">
      <h3>Recovery points</h3>
      <p v-if="!s.history.length" class="muted">No backups taken from this system yet.</p>
      <div v-else class="table-wrap">
        <table>
          <thead><tr><th>Reference</th><th>When</th><th>By</th><th>Status</th><th>Size</th><th>Contents</th><th></th></tr></thead>
          <tbody>
            <template v-for="b in s.history" :key="b.id">
              <tr>
                <td><b>{{ b.reference }}</b><small class="muted"> {{ b.kind === 'before_maintenance' ? 'before a change' : '' }} {{ b.note }}</small></td>
                <td class="num">{{ when(b.finished_at || b.started_at) }}</td>
                <td>{{ b.by }}</td>
                <td><span class="pill" :class="tone(b.status)">{{ REC[b.status] ?? b.status }}</span><small v-if="b.failure" class="muted"> {{ b.failure }}</small></td>
                <td class="num">{{ b.size_bytes ? mb(b.size_bytes) : '—' }}</td>
                <td class="small">{{ b.tables ? `${b.tables} tables, ${b.rows.toLocaleString()} rows · v${b.app_version}` : '' }}
                  <small v-if="b.sha256" class="muted mono" :title="b.sha256">SHA-256 {{ b.sha256.slice(0, 12) }}…</small></td>
                <td><button v-if="s.may_take && b.sha256" class="btn-quiet btn-small" @click="check.id = check.id === b.id ? '' : b.id">Check file</button></td>
              </tr>
              <tr v-if="check.id === b.id">
                <td colspan="7">
                  <div class="row">
                    <input type="file" accept=".gbbak" aria-label="Backup file" @change="check.file = ($event.target as HTMLInputElement).files?.[0] ?? null" />
                    <input v-model="check.passphrase" type="password" placeholder="Passphrase" aria-label="Passphrase" />
                    <button class="btn-primary btn-small" :disabled="busy || !check.file || !check.passphrase" @click="verify(b)">{{ busy ? 'Checking…' : 'Check' }}</button>
                  </div>
                  <small class="muted">The file is opened on the server only to check it, then thrown away.</small>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <h3>Backup layers</h3>
      <ul class="layers">
        <li v-for="l in s.layers" :key="l.name">
          <span class="pill" :class="tone(l.state)">{{ STATE[l.state] ?? l.state }}</span>
          <div><b>{{ l.name }}</b><p class="small muted">{{ l.detail }}</p></div>
        </li>
      </ul>
    </section>

    <details class="card">
      <summary><b>Coverage, schedule, recovery objectives and risks</b></summary>
      <h4>Covered</h4><ul class="small"><li v-for="c in s.coverage" :key="c">{{ c }}</li></ul>
      <h4>Schedule</h4><p class="small">{{ s.schedule.automatic ? 'Automatic.' : 'Not automatic.' }} {{ s.schedule.why }}</p>
      <h4>Recovery point (how much could be lost)</h4><p class="small">{{ s.objectives.rpo }}</p>
      <h4>Recovery time (how long to be back)</h4><p class="small">{{ s.objectives.rto }}</p>
      <h4>Outstanding risks</h4><ul class="small"><li v-for="r in s.risks" :key="r">{{ r }}</li></ul>
      <h4>Restoring</h4>
      <p class="small">Never from this screen. A backup is restored into a separate, empty database with
        <code>python -m app.restore_backup FILE.gbbak --target …</code>, which refuses the live database and checks the result.
        The full steps are in <code>documentation/DISASTER-RECOVERY.md</code> in the GitHub repository, readable even when this system is down.</p>
    </details>
  </template>
</template>

<style scoped>
.bk-head { display: flex; justify-content: space-between; align-items: center; gap: 1rem; flex-wrap: wrap; border-left: 4px solid var(--line); }
.bk-head.good { border-left-color: var(--green); }
.bk-head.warn { border-left-color: var(--amber, #c98a1a); }
.bk-head.bad { border-left-color: var(--red, #c0392b); }
.state { font-size: 1.1rem; }
.grid2 { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: .6rem; margin: .6rem 0; }
.layers { list-style: none; padding: 0; margin: 0; }
.layers li { display: grid; grid-template-columns: 200px 1fr; gap: .7rem; padding: .5rem 0; border-top: 1px solid var(--line); align-items: start; }
.pill.good { background: rgba(60, 160, 90, .18); }
.pill.warn { background: rgba(201, 138, 26, .2); }
.pill.bad { background: rgba(192, 57, 43, .22); }
.mono { font-family: ui-monospace, monospace; }
@media (max-width: 640px) { .layers li { grid-template-columns: 1fr; } }
</style>
