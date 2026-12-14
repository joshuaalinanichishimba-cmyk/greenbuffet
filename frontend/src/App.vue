<script setup lang="ts">
import { onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import LockScreen from './components/LockScreen.vue'
import SignOutDialog from './components/SignOutDialog.vue'
import ConfirmIdentity from './components/auth/ConfirmIdentity.vue'
import LockWarning from './components/auth/LockWarning.vue'
import QuickSignInPrompt from './components/auth/QuickSignInPrompt.vue'
import { startPresence, stopPresence } from './services/presence'
import { reachable, startOffline, stopOffline } from './services/offline'
import { logEvent, reportAfterSync, reportIn } from './services/offlineDevice'
import { api, getToken } from './services/api'
import { session } from './stores/session'

const router = useRouter()

// The API client raises this when a token is rejected, so an expired shift
// lands on the sign-in page instead of a screen full of failed requests.
function onSessionEnded() {
  // An offline sign-in is not a server session: a refused saved token must
  // not throw the cashier out in the middle of a sale.
  if (session.offline.value) return
  session.signOut()
  if (router.currentRoute.value.path !== '/login') router.replace('/login')
}
// The background check of a kept sign-in came back different (signed out,
// server out of reach, permissions or a required step changed): the page on
// view is checked again by the router, which sends the person where they
// belong.
function onSessionChecked() {
  const here = router.currentRoute.value
  if (session.offline.value) return
  if (session.needsOfflineUnlock.value && !session.signedIn.value) {
    if (here.path !== '/offline-unlock') router.replace('/offline-unlock')
    return
  }
  if (!session.signedIn.value) {
    if (!here.meta.public) router.replace('/login')
    return
  }
  router.replace({ path: here.path, query: here.query, hash: here.hash, force: true }).catch(() => undefined)
}
// The server says this screen is locked (another tab locked it, or the
// inactivity timer ran out while a request was on its way).
function onLocked() {
  if (session.offline.value) return
  session.locked.value = true
}
// An owner without two-step sign-in: straight to setting it up.
function onTwoStep() {
  if (session.user.value) session.user.value = { ...session.user.value, two_step_required: true }
  if (!router.currentRoute.value.path.startsWith('/profile/security')) router.replace('/profile/security')
}

// The heartbeat runs whenever someone is signed in.
watch(() => session.signedIn.value, (on) => {
  if (on && !session.offline.value) startPresence(() => router.currentRoute.value.path)
  else stopPresence()
  // Offline sales waiting on this device are sent for whoever signs in
  // online (an offline sign-in cannot send: the server needs a real one).
  if (on && session.user.value && !session.offline.value) {
    startOffline(session.user.value.id, session.can('cash.approve'))
    reportAfterSync(session.user.value.id)
    // Tells the server what this device holds, and learns at once whether
    // the device or this person's offline pass has been revoked.
    reportIn(session.user.value.id).catch(() => undefined)
  } else {
    stopOffline()
    reportAfterSync('')
  }
}, { immediate: true })

// Signed in offline and the server answers again: if the sign-in saved on
// this device is the same person's and still good, carry on online at once
// (and send the sales). Otherwise the banner asks for an online sign-in,
// once the sale on screen is finished.
watch(reachable, async (ok) => {
  if (!ok || !session.offline.value || !getToken()) return
  try {
    const me = await api.me()
    if (me.user.id === session.user.value?.id) {
      session.offline.value = false
      session.offlineUntil.value = null
      session.connected.value = true
      session.user.value = me.user
      session.permissions.value = me.permissions
      startOffline(me.user.id, me.permissions.includes('cash.approve'))
      reportAfterSync(me.user.id)
      reportIn(me.user.id).catch(() => undefined)
    }
  } catch {
    /* no good saved sign-in for this person: the banner takes over */
  }
})

// Offline, the server cannot lock an idle screen, so the device does: after
// a few quiet minutes the offline sign-in ends and the PIN is asked again.
const OFFLINE_IDLE_MS = 5 * 60_000
let lastActive = Date.now()
const touch = () => (lastActive = Date.now())
let idleTimer: number | undefined
function checkIdle() {
  if (session.offline.value && Date.now() - lastActive > OFFLINE_IDLE_MS) {
    logEvent('offline_locked', 'Locked after inactivity', session.user.value?.id, session.user.value?.name)
    session.leaveOffline()
    session.needsOfflineUnlock.value = true
    router.replace('/offline-unlock')
  }
}

onMounted(() => {
  for (const ev of ['pointerdown', 'keydown', 'touchstart']) window.addEventListener(ev, touch, { passive: true })
  idleTimer = window.setInterval(checkIdle, 20_000)
  window.addEventListener('gb-session-ended', onSessionEnded)
  window.addEventListener('gb-locked', onLocked)
  window.addEventListener('gb-two-step', onTwoStep)
  window.addEventListener('gb-session-checked', onSessionChecked)
})
onUnmounted(() => {
  window.clearInterval(idleTimer)
  for (const ev of ['pointerdown', 'keydown', 'touchstart']) window.removeEventListener(ev, touch)
  window.removeEventListener('gb-session-ended', onSessionEnded)
  window.removeEventListener('gb-locked', onLocked)
  window.removeEventListener('gb-two-step', onTwoStep)
  window.removeEventListener('gb-session-checked', onSessionChecked)
  stopPresence()
})
</script>

<template>
  <RouterView />
  <SignOutDialog />
  <LockScreen />
  <LockWarning />
  <ConfirmIdentity />
  <QuickSignInPrompt v-if="session.signedIn.value && !session.offline.value" />
</template>
