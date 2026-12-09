<!--
  /change-password: the required first change of a temporary password.

  Three different things are kept apart:
  1. This page: an owner gave the account a temporary password, and the
     person must replace it before seeing anything else. The router sends
     every other page here until it is done, so "Back" can only sign out.
  2. Changing a known password later: Profile, Security (its own form).
  3. A forgotten password: /forgot-password and the emailed link, which
     never ask for the old password.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, ApiError, COOKIE_SESSION } from '../services/api'
import { session, takeSignInPassword } from '../stores/session'
import Icon from '../components/Icon.vue'
import AuthLayout from '../components/auth/AuthLayout.vue'
import PasswordInput from '../components/auth/PasswordInput.vue'
import PasswordRules from '../components/auth/PasswordRules.vue'

const router = useRouter()
const current = ref('')
const next = ref('')
const confirm = ref('')
const ok = ref(false)
const error = ref('')
const busy = ref(false)
const filled = ref(false)
const done = ref(false)
const required = computed(() => !!session.user.value?.must_change_password)

onMounted(() => {
  // When the person has just typed the temporary password on the sign-in
  // page it is carried over, so they are not asked for it twice.
  current.value = takeSignInPassword()
  filled.value = !!current.value
  window.setTimeout(() => document.getElementById(filled.value ? 'new' : 'cur')?.focus(), 0)
})

async function leave() {
  if (required.value) {
    // Nothing behind this page may be opened yet: leaving means signing out.
    if (!window.confirm('Sign out without setting your password? You will need the temporary password again to sign in.')) return
    await session.signOutEverywhere()
    router.replace('/login')
  } else {
    router.replace('/profile/security')
  }
}

async function submit() {
  error.value = ''
  if (!current.value) {
    error.value = 'Enter the temporary password you were given.'
    return
  }
  if (!ok.value) {
    error.value = next.value !== confirm.value ? 'The two new passwords do not match.' : 'The new password does not meet every requirement yet.'
    return
  }
  busy.value = true
  try {
    const result = await api.changePassword(current.value, next.value)
    session.adoptToken(result.cookie_session ? COOKIE_SESSION : result.token, result.expires_at)
    if (session.user.value) session.user.value.must_change_password = false
    done.value = true
    current.value = next.value = confirm.value = ''
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Your password could not be saved. Try again.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AuthLayout v-if="done" title="Password saved" icon="check"
              lead="Your own password is set. Other devices were signed out; this one stays signed in.">
    <button type="button" class="primary" @click="router.replace('/')">Continue</button>
  </AuthLayout>

  <AuthLayout v-else :title="required ? 'Set your own password' : 'Change your password'"
              :back="{ label: required ? 'Sign out' : 'Back' }" @back="leave">
    <p v-if="required" class="alert info" role="note"><Icon name="lock" :size="18" />
      <span>You signed in with a temporary password from an owner. Choose your own before you continue: only you
        should know it.</span></p>
    <form novalidate @submit.prevent="submit">
      <PasswordInput v-if="!filled" id="cur" v-model="current" :label="required ? 'Temporary password' : 'Current password'"
                     autocomplete="current-password" />
      <PasswordInput id="new" v-model="next" label="New password" autocomplete="new-password" describedby="rules" />
      <PasswordInput id="con" v-model="confirm" label="Confirm new password" autocomplete="new-password"
                     :invalid="!!confirm && confirm !== next" describedby="rules" />
      <PasswordRules id="rules" v-model:valid="ok" :password="next" :confirm="confirm"
                     :email="session.user.value?.email ?? undefined" :name="session.user.value?.name" />
      <p v-if="error" class="alert error" role="alert"><Icon name="alert" :size="18" /><span>{{ error }}</span></p>
      <button class="primary" :disabled="busy || !next || !confirm">
        <span v-if="busy" class="spinner" aria-hidden="true" />{{ busy ? 'Saving…' : 'Save password' }}
      </button>
    </form>
  </AuthLayout>
</template>
