<!--
  Offline sign-in. Shown when the system is opened and the server cannot be
  reached. A cashier whose offline access was prepared on this device picks
  their name and types their PIN; the device checks the signed pass and the
  PIN itself and opens the till for cash sales only.

  Nothing here talks to the server. When the server answers again the page
  says so and sends people to the normal sign-in. There is no way round it:
  no master PIN, no skip button.
-->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import logo from '../assets/logo-full.png'
import Icon from '../components/Icon.vue'
import { api } from '../services/api'
import { lastSynced, reachable, waitingCount, waitingNgwee } from '../services/offline'
import { device, loadDevice, passes, supported, unlockOffline, unlockWithBiometric } from '../services/offlineDevice'
import { session } from '../stores/session'
import { kwacha } from '../services/money'

const router = useRouter()

// The way out when the connection is back, or this was opened by mistake:
// the normal sign-in page (no dead end).
function toSignIn() {
  session.needsOfflineUnlock.value = false
  router.replace('/login')
}
const chosen = ref('')
const pin = ref('')
const error = ref('')
const busy = ref(false)
const waitLeft = ref(0)
const box = ref<HTMLInputElement | null>(null)
let timer: number | undefined
let ping: number | undefined

const when = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'never'
const ready = computed(() => passes.value.filter((p) => p.state === 'ready'))
const person = computed(() => passes.value.find((p) => p.user_id === chosen.value) ?? null)

// Why offline sign-in cannot be used here, in plain words, or '' when it can.
const blocked = computed(() => {
  if (!supported()) return 'This browser cannot do offline sign-in. Use the installed app on a secure (https) address.'
  if (!device.value) return 'This device has not been registered for offline access.'
  if (device.value.status === 'revoked') return 'This device was revoked by an owner. Online sign-in is required.'
  if (device.value.status === 'waiting') return 'This device is waiting for an owner to approve it for offline use.'
  if (!passes.value.length) return 'Nobody has prepared offline access on this device yet.'
  if (!ready.value.length) return 'Offline access on this device has expired or is locked. Online verification is required.'
  return ''
})

onMounted(async () => {
  await loadDevice()
  if (ready.value.length === 1) chosen.value = ready.value[0].user_id
  // While here, check now and then whether the server is back.
  ping = window.setInterval(() => api.health().then(backOnline, () => undefined), 15_000)
})
onUnmounted(() => {
  window.clearInterval(timer)
  window.clearInterval(ping)
})

watch(reachable, (ok) => ok && backOnline())

async function backOnline() {
  // The server answers: the normal sign-in (or the saved one) takes over.
  session.needsOfflineUnlock.value = false
  session.connected.value = true
  session.ready.value = false
  await router.replace(session.signedIn.value && session.offline.value ? '/till' : '/')
}

function countDown(seconds: number) {
  waitLeft.value = seconds
  window.clearInterval(timer)
  timer = window.setInterval(() => {
    waitLeft.value -= 1
    if (waitLeft.value <= 0) window.clearInterval(timer)
  }, 1000)
}

async function unlockBiometric() {
  if (!chosen.value || waitLeft.value > 0) return
  busy.value = true
  error.value = ''
  try {
    const r = await unlockWithBiometric(chosen.value)
    if (r.ok) {
      session.enterOffline(r.payload)
      await router.replace('/till')
      return
    }
    error.value = r.reason
    if (r.wait_seconds) countDown(r.wait_seconds)
  } finally {
    busy.value = false
  }
}

async function unlock() {
  if (!chosen.value || !pin.value || waitLeft.value > 0) return
  busy.value = true
  error.value = ''
  try {
    const r = await unlockOffline(chosen.value, pin.value)
    pin.value = ''
    if (r.ok) {
      session.enterOffline(r.payload)
      await router.replace('/till')
      return
    }
    error.value = r.reason
    if (r.wait_seconds) countDown(r.wait_seconds)
  } catch {
    error.value = 'The device could not check the PIN. Try again.'
  } finally {
    busy.value = false
    box.value?.focus()
  }
}
</script>

<template>
  <main class="screen">
    <form class="card" @submit.prevent="unlock">
      <img :src="logo" alt="" class="logo" width="140" height="48" />
      <div class="brand">
        <b>THE GREEN BUFFET</b>
        <span>Restaurant Management System</span>
      </div>
      <h1>Offline Mode</h1>
      <p class="lead">No internet connection. Authorized offline cash transactions remain available.</p>

      <div v-if="blocked" class="state warn" role="status">
        <Icon name="alert" :size="20" />
        <span>{{ blocked }}</span>
      </div>

      <template v-else>
        <fieldset class="people">
          <legend>Who is at the till?</legend>
          <label v-for="p in passes" :key="p.user_id" class="person" :class="{ on: chosen === p.user_id, off: p.state !== 'ready' }">
            <input v-model="chosen" type="radio" name="who" :value="p.user_id" :disabled="p.state !== 'ready'" />
            <span class="name">{{ p.name }}</span>
            <span class="muted small">{{ p.role }} ·
              {{ p.state === 'ready' ? `until ${when(p.expires_at)}` : p.state === 'expired' ? 'expired' : 'locked' }}</span>
          </label>
        </fieldset>
        <label for="pin" class="lbl">Offline PIN</label>
        <input id="pin" ref="box" v-model="pin" class="pin" type="password" inputmode="numeric" autocomplete="off"
               maxlength="12" :disabled="busy || !chosen" placeholder="Your PIN" />
        <p v-if="error" class="error" role="alert">{{ error }}<template v-if="waitLeft > 0"> ({{ waitLeft }} s)</template></p>
        <button class="go" :disabled="busy || !chosen || !pin || waitLeft > 0">
          {{ busy ? 'Checking...' : 'Unlock Offline POS' }}
        </button>
        <button v-if="person?.biometric && person.state === 'ready'" type="button" class="alt"
                :disabled="busy || waitLeft > 0" @click="unlockBiometric">
          Use fingerprint or face instead
        </button>
      </template>

      <dl class="facts">
        <div><dt>This device</dt><dd>{{ device ? `${device.name} (${device.status})` : 'Not registered' }}</dd></div>
        <div v-if="person"><dt>Offline access until</dt><dd>{{ when(person.expires_at) }}</dd></div>
        <div><dt>Last checked with the server</dt><dd>{{ when(device?.checked_at) }}</dd></div>
        <div><dt>Last sales sent</dt><dd>{{ when(lastSynced) }}</dd></div>
        <div><dt>Sales waiting to send</dt><dd>{{ waitingCount }}<template v-if="waitingCount"> · {{ kwacha(waitingNgwee) }}</template></dd></div>
      </dl>
      <p class="muted small">Card, mobile money and Lenco payments need the internet and are off until it is back.
        Discounts, refunds and everything outside the till also wait for the connection.</p>
      <button type="button" class="back-link" @click="toSignIn">Back to staff sign in</button>
    </form>
  </main>
</template>

<style scoped>
.screen { min-height: 100vh; min-height: 100dvh; display: grid; place-items: center; padding: 1.5rem 1rem;
  background: radial-gradient(circle at 18% 12%, var(--leaf) 0, transparent 46%), var(--cream); }
.card { width: min(480px, 100%); background: var(--paper); color: var(--ink); border: 1px solid var(--line);
  border-radius: 20px; padding: 1.5rem clamp(1rem, 4vw, 1.75rem); display: grid; gap: .75rem; box-shadow: var(--shadow); }
.logo { width: 140px; height: auto; background: #F7F5EF; padding: 6px 8px; border-radius: 12px; }
.brand { display: grid; gap: .1rem; }
.brand b { letter-spacing: .08em; color: var(--green-deep); }
.brand span { color: var(--muted); font-size: .9rem; }
h1 { margin: 0; font-size: clamp(1.4rem, 5vw, 1.8rem); font-weight: 900; color: var(--brown); }
.lead { margin: 0; }
.state { display: flex; gap: .6rem; align-items: flex-start; padding: .75rem .9rem; border-radius: 12px; background: var(--warn-soft); }
.state :deep(svg) { flex: none; margin-top: .1rem; }
.people { border: 0; padding: 0; margin: 0; display: grid; gap: .4rem; }
.people legend { font-weight: 700; margin-bottom: .3rem; }
.person { display: grid; grid-template-columns: auto 1fr; column-gap: .6rem; align-items: center; padding: .6rem .8rem;
  border: 1.5px solid var(--line); border-radius: 12px; cursor: pointer; min-height: 48px; }
.person input { grid-row: span 2; }
.person.on { border-color: var(--green); background: var(--leaf-soft); }
.person.off { opacity: .6; cursor: not-allowed; }
.name { font-weight: 700; }
.lbl { font-weight: 700; }
.pin { font-size: 1.4rem; letter-spacing: .3em; padding: .65rem .8rem; border: 1.5px solid var(--line); border-radius: 12px;
  background: var(--paper); color: var(--ink); min-height: 52px; }
.go { min-height: 52px; border: 0; border-radius: 999px; background: var(--green); color: var(--green-ink); font-weight: 800;
  font-size: 1.05rem; cursor: pointer; }
.alt { min-height: 48px; border: 1.5px solid var(--green); border-radius: 999px; background: transparent;
  color: var(--green-deep); font-weight: 700; cursor: pointer; }
.alt:disabled { opacity: .55; cursor: not-allowed; }
.go:disabled { opacity: .55; cursor: not-allowed; }
.error { color: var(--danger); font-weight: 600; margin: 0; }
.facts { margin: 0; display: grid; gap: .3rem; font-size: .88rem; border-top: 1px solid var(--line); padding-top: .7rem; }
.facts div { display: flex; justify-content: space-between; gap: 1rem; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; text-align: right; font-weight: 600; }
.small { font-size: .82rem; }
.muted { color: var(--muted); }
.back-link { background: none; border: 0; padding: .5rem 0; font: inherit; font-weight: 600; color: var(--green-deep); text-decoration: underline; cursor: pointer; justify-self: center; min-height: 44px; }
</style>
