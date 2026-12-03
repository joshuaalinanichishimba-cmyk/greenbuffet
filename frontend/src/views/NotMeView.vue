<!--
  The page the "If it was NOT you" link in a new-device email opens.

  The token is after a "#", so it never reaches a server log. Nothing
  happens on opening the page (email scanners open links on their own); the
  person presses the button. That ends every session of the account, the
  stranger's included, makes the old sign-ins useless, asks for a new
  password and emails a reset link. The link can only shut the account,
  never open it, and works once.
-->
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { ApiError, api } from '../services/api'
import logo from '../assets/logo-full.png'

const token = ref('')
const busy = ref(false)
const error = ref('')
const done = ref<{ ended: number; reset_sent: boolean; to: string } | null>(null)

onMounted(() => {
  const found = new URLSearchParams(window.location.hash.slice(1)).get('token') ?? ''
  token.value = found
  // Out of the address bar and the history at once.
  window.history.replaceState(null, '', '/not-me')
  if (!found) error.value = 'This page needs the link from the email. Open the email again and use its link.'
})

async function shutOut() {
  busy.value = true
  error.value = ''
  try {
    done.value = await api.post('/auth/not-me', { token: token.value })
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not reach the system. Try again in a moment.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="screen">
    <div class="card">
      <img :src="logo" alt="The Green Buffet" class="logo" width="140" height="48" />
      <template v-if="done">
        <h1>Everyone is signed out</h1>
        <p>{{ done.ended }} device{{ done.ended === 1 ? ' was' : 's were' }} signed out of your account, including the
          one that was not you. The owners have been told.</p>
        <p v-if="done.reset_sent">A link to choose a new password is on its way to <b>{{ done.to }}</b>. It works for 10 minutes.</p>
        <p v-else>Choose a new password with <RouterLink to="/forgot-password">Forgot your password</RouterLink>, or ask an owner.</p>
        <p class="hint">Use a password you do not use anywhere else.</p>
      </template>
      <template v-else>
        <h1>This sign-in was not me</h1>
        <p>Pressing the button signs out <b>every device</b> on your account at once, including the one you do not
          recognise, and asks you for a new password. The owners are told.</p>
        <p class="hint">If it was you after all (a new phone, a different browser), close this page; nothing changes.</p>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <button :disabled="busy || !token" @click="shutOut">{{ busy ? 'Signing everyone out…' : 'Sign out every device' }}</button>
      </template>
    </div>
  </main>
</template>

<style scoped>
.screen { min-height: 100vh; min-height: 100dvh; display: grid; place-items: center; padding: 1.5rem 1rem;
  background: radial-gradient(circle at 18% 12%, var(--leaf) 0, transparent 46%), var(--cream); }
.card { width: min(440px, 100%); background: var(--paper); color: var(--ink); border: 1px solid var(--line); border-radius: 20px;
  padding: 1.75rem; display: grid; gap: .6rem; box-shadow: var(--shadow); }
.logo { width: 156px; height: auto; background: #F7F5EF; padding: 6px 8px; border-radius: 12px; }
h1 { font-size: 1.5rem; font-weight: 900; margin: .2rem 0 0; color: var(--brown); }
p { margin: 0; }
button { min-height: 50px; margin-top: .5rem; border: 0; border-radius: 999px; background: var(--danger); color: #fff;
  font-weight: 800; font-size: 1rem; cursor: pointer; }
button[disabled] { opacity: .6; }
.hint { color: var(--muted); font-size: .9rem; }
.error { color: var(--danger); font-weight: 600; }
</style>
