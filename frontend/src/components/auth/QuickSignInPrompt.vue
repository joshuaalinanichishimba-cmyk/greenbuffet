<!--
  "Make signing in easier" (1.49.0). Offered to management accounts that
  have not set up quick sign-in, on a device that can do it, after they sign
  in. Never forced: "Not now" hides it on this device for two weeks.
-->
<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { session } from '../../stores/session'
import { deviceCanUnlock, isManagement } from '../../services/staffAuth'

const router = useRouter()
const show = ref(false)
const SNOOZE_MS = 14 * 24 * 3600_000
const key = (id: string) => `gb-quick-later:${id}`

watch(() => [session.user.value?.id, session.user.value?.passkeys, session.locked.value] as const, async ([id, keys, locked]) => {
  show.value = false
  const u = session.user.value
  if (!id || locked || !u || !isManagement(u.role_id) || keys || u.must_change_password || u.demo) return
  if (u.passkey_allowed === false) return
  try {
    const later = Number(localStorage.getItem(key(id)) || 0)
    if (later && Date.now() - later < SNOOZE_MS) return
  } catch { /* no storage: ask anyway */ }
  if (!(await deviceCanUnlock())) return
  // Not on top of the sign-in or set-up screens.
  if (/^\/(login|change-password|activate|profile\/security)/.test(router.currentRoute.value.path)) return
  show.value = true
}, { immediate: true })

function later() {
  const id = session.user.value?.id
  try { if (id) localStorage.setItem(key(id), String(Date.now())) } catch { /* fine */ }
  show.value = false
}
function setUp() {
  later()
  router.push('/profile/security#quick-sign-in')
}
</script>

<template>
  <aside v-if="show" class="offer" role="dialog" aria-labelledby="qs-title">
    <h2 id="qs-title">Make signing in easier</h2>
    <p>Use your fingerprint, Face ID or device PIN to sign in faster on this device. Your fingerprint or face never
      leaves your device and is never sent to Green Buffet.</p>
    <div class="row">
      <button type="button" class="btn btn-primary" @click="setUp">Set up quick sign-in</button>
      <button type="button" class="btn btn-ghost" @click="later">Not now</button>
      <RouterLink to="/help/sign-in" class="link" @click="show = false">Learn how it works</RouterLink>
    </div>
  </aside>
</template>

<style scoped>
.offer { position: fixed; left: 16px; bottom: 16px; z-index: 230; width: min(380px, calc(100% - 32px));
  background: var(--paper); color: var(--ink); border: 1px solid var(--line); border-radius: 14px;
  padding: 1rem 1.1rem; box-shadow: var(--shadow); display: grid; gap: .5rem; }
h2 { font-size: 1.05rem; margin: 0; }
p { margin: 0; line-height: 1.45; font-size: .93rem; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; }
.link { color: var(--green-deep); font-weight: 600; font-size: .9rem; }
</style>
