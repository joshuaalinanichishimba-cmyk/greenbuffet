<!--
  The private demo link (1.38.0): pos.example.com/demo#<key>.
  Lists the made-up demo accounts, one per role, and opens one with a tap.
  No password is shown or typed. The key sits after "#", so it never reaches
  a server log; it is kept only for this browser tab (sessionStorage) so
  "Switch demo account" can come back here, and is taken out of the address
  bar so it is not shown on a shared screen. The server decides everything:
  which accounts are listed and what a demo account may change
  (backend/app/services/demo.py).
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, ApiError, serverWaking } from '../services/api'
import { session } from '../stores/session'
import { landingPage } from '../services/preferences'
import AuthLayout from '../components/auth/AuthLayout.vue'
import Icon from '../components/Icon.vue'

const KEPT = 'gb-demo-key'
const router = useRouter()
const key = ref('')
const accounts = ref<{ id: string; name: string; role_id: string; role_label: string }[]>([])
const loading = ref(true)
const opening = ref('')
const error = ref('')

const SEES: Record<string, string> = {
  owner: 'Everything: sales, money, people, reports and approvals.',
  manager: 'Running the day: orders, stock, staff and the till.',
  cashier: 'The counter till, orders and receipts.',
  kitchen: 'The kitchen screen and food safety.',
  accountant: 'The books, spending and statements.',
  analyst: 'Business analytics, read only.',
  it: 'The IT workspace: health, performance and security.',
}

const noKey = computed(() => !key.value)

function readKey(): string {
  const fromHash = decodeURIComponent(window.location.hash.replace(/^#/, '')).trim()
  if (fromHash) {
    try { sessionStorage.setItem(KEPT, fromHash) } catch { /* private mode: keep it in the page only */ }
    history.replaceState(history.state, '', window.location.pathname)
    return fromHash
  }
  try { return sessionStorage.getItem(KEPT) ?? '' } catch { return '' }
}

function explain(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    if (e.status === 0) return 'The server could not be reached. Check the connection and try again.'
    return e.message || fallback
  }
  return fallback
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    accounts.value = (await api.demoAccounts(key.value)).accounts
  } catch (e) {
    accounts.value = []
    if (e instanceof ApiError && e.status === 403) {
      try { sessionStorage.removeItem(KEPT) } catch { /* nothing kept */ }
    }
    error.value = explain(e, 'The demo accounts could not be loaded.')
  } finally {
    loading.value = false
  }
}

async function open(id: string) {
  if (opening.value) return
  opening.value = id
  error.value = ''
  try {
    const result = await session.signInDemo(key.value, id)
    router.replace(result.user.must_change_password ? '/change-password' : landingPage(session.can))
  } catch (e) {
    error.value = explain(e, 'That account could not be opened.')
  } finally {
    opening.value = ''
  }
}

onMounted(() => {
  key.value = readKey()
  if (key.value) load()
  else loading.value = false
})
</script>

<template>
  <AuthLayout title="Demo accounts" lead="Tap a role to look around as that person. These are made-up accounts with made-up data."
              :back="{ to: '/login', label: 'Staff sign in' }">
    <p v-if="noKey" class="alert info" role="status"><Icon name="info" :size="18" />
      <span>This page needs the full demo link, including the part after “#”. Ask the person who sent it.</span></p>

    <p v-if="loading" class="muted" role="status">
      <span class="spinner" aria-hidden="true" />
      {{ serverWaking ? 'The server is starting after a quiet spell. This can take up to a minute.' : 'Loading the demo accounts…' }}
    </p>

    <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>

    <ul v-if="accounts.length" class="demo-list">
      <li v-for="a in accounts" :key="a.id">
        <button type="button" class="demo-account" :disabled="!!opening" @click="open(a.id)">
          <span class="demo-role">{{ a.role_label }}</span>
          <span class="demo-name">{{ a.name }}</span>
          <span class="demo-sees">{{ SEES[a.role_id] ?? '' }}</span>
          <span v-if="opening === a.id" class="spinner" aria-hidden="true" />
        </button>
      </li>
    </ul>
    <p v-else-if="!loading && !error && !noKey" class="muted">There are no demo accounts on this system.</p>

    <template #footer>
      <p class="muted small">Demo accounts can use the screens but cannot change accounts, passwords, email, settings or
        security, and cannot send email. Real staff sign in on the normal sign-in page.</p>
    </template>
  </AuthLayout>
</template>

<style scoped>
.demo-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.6rem; }
.demo-account {
  width: 100%; text-align: left; display: grid; grid-template-columns: 1fr auto; gap: 0.15rem 0.75rem;
  padding: 0.8rem 1rem; border-radius: 12px; border: 1px solid var(--line, #d9e3d6);
  background: var(--card, #fff); color: inherit; cursor: pointer; min-height: 44px;
}
.demo-account:hover:not(:disabled), .demo-account:focus-visible { border-color: var(--green, #2e7d32); }
.demo-account:disabled { opacity: 0.6; cursor: wait; }
.demo-role { font-weight: 700; }
.demo-name { grid-column: 1; color: var(--muted, #5b6b58); font-size: 0.9rem; }
.demo-sees { grid-column: 1; font-size: 0.85rem; color: var(--muted, #5b6b58); }
.demo-account .spinner { grid-column: 2; grid-row: 1 / span 3; align-self: center; }
</style>
