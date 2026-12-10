<!--
  Install the app: how to put The Green Buffet on a phone, tablet or
  computer, so it opens from the home screen like any other app, full screen,
  and keeps the screens on the device for when the internet drops.

  Open to everyone, signed in or not, because staff install it before they
  sign in. It picks the steps for the device in hand and offers the others.
  Where the browser has its own install prompt the big button opens it; on
  iPhone and iPad the steps say how, because Safari has no button. On a
  computer it shows a code to scan, so a phone opens the same address
  without typing it.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import QRCode from 'qrcode'
import Icon from '../components/Icon.vue'
import logo from '../assets/logo-full.png'
import { install, type Platform } from '../services/install'
import { api } from '../services/api'
import { session } from '../stores/session'

type Device = 'iphone' | 'android' | 'computer'
const fromPlatform = (p: Platform): Device => (p === 'iphone' ? 'iphone' : p === 'android' ? 'android' : 'computer')
const device = ref<Device>(fromPlatform(install.platform))
const qr = ref('')
const note = ref('')
const address = `${window.location.origin}/install`
// What the code points a phone at. On the server computer the page is open
// on localhost, which a phone cannot reach, so the server is asked for its
// address on the restaurant's network instead.
const phoneAddress = ref(address)
const others = ref<string[]>([])
const onThisComputer = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)
const phoneCanInstall = computed(() => phoneAddress.value.startsWith('https://'))
const onPhone = install.platform === 'iphone' || install.platform === 'android'
const back = computed(() => (session.signedIn.value ? '/' : '/login'))

onMounted(async () => {
  if (onPhone) return
  if (onThisComputer) {
    try {
      const r = await api.get<{ addresses: string[] }>('/install/addresses')
      if (r.addresses.length) {
        phoneAddress.value = `${r.addresses[0]}/install`
        others.value = r.addresses.slice(1).map((a) => `${a}/install`)
      }
    } catch {
      /* the code then shows this page's own address */
    }
  }
  qr.value = await QRCode.toDataURL(phoneAddress.value, { margin: 1, width: 200 })
})

async function installNow() {
  const outcome = await install.prompt()
  note.value = outcome === 'accepted'
    ? 'Installed. Look for The Green Buffet on your home screen or in your apps.'
    : outcome === 'dismissed' ? 'Not installed. Press the button again whenever you are ready.' : ''
}
</script>

<template>
  <main class="screen">
    <div class="card">
      <img :src="logo" alt="The Green Buffet" class="logo" width="140" height="48" />
      <h1>Install Green Buffet on your device</h1>
      <p class="lead">Open Green Buffet directly from your home screen or desktop. It works like an app, and approved devices can continue permitted cash operations during a connection interruption.</p>

      <div v-if="install.installed.value" class="state good" role="status">
        <Icon name="phone" :size="20" />
        <span>You are using the installed app. Nothing more to do.</span>
      </div>

      <div v-else-if="!install.secure" class="state warn" role="status">
        <Icon name="alert" :size="20" />
        <div>
          <b>This address cannot be installed</b>
          <span>Phones only install an app from a secure address, one that starts with https. This one is
            <code>{{ address.replace('/install', '') }}</code>. Ask whoever looks after the system for the
            https address and open this page there. The system itself still works here in the browser.</span>
        </div>
      </div>

      <template v-else>
        <button v-if="install.canPrompt.value" class="go" @click="installNow">
          <Icon name="down" :size="20" /> Install the app
        </button>
        <p v-if="note" class="note" role="status">{{ note }}</p>
      </template>

      <div class="tabs" role="tablist" aria-label="Your device">
        <button v-for="d in (['iphone', 'android', 'computer'] as Device[])" :key="d" role="tab"
          :aria-selected="device === d" :class="{ on: device === d }" @click="device = d">
          {{ d === 'iphone' ? 'iPhone or iPad' : d === 'android' ? 'Android' : 'Computer' }}
        </button>
      </div>

      <ol v-if="device === 'iphone'" class="steps">
        <li>Open this page in <b>Safari</b>. If you are using an in-app browser, choose Open in Safari first.</li>
        <li>Tap the <b>Share</b> button: the square with an arrow pointing up, at the bottom of the screen
          (at the top on iPad).</li>
        <li>Scroll down and tap <b>Add to Home Screen</b>.</li>
        <li>Leave the name as <b>Green Buffet</b> and tap <b>Add</b>.</li>
        <li>Open it from the new icon on your home screen, and sign in there.</li>
      </ol>
      <ol v-else-if="device === 'android'" class="steps">
        <li>Open this page in <b>Chrome</b> (Samsung Internet and Edge work too).</li>
        <li v-if="install.canPrompt.value && install.platform === 'android'">Tap <b>Install the app</b> above,
          then <b>Install</b>.</li>
        <li v-else>Tap the <b>three dots</b> menu at the top right, then <b>Install app</b> or
          <b>Add to Home screen</b>, then <b>Install</b>.</li>
        <li>Open <b>Green Buffet</b> from your home screen or app drawer, and sign in there.</li>
      </ol>
      <ol v-else class="steps">
        <li>Open this page in <b>Chrome</b> or <b>Edge</b>.</li>
        <li v-if="install.canPrompt.value && !onPhone">Press <b>Install the app</b> above.</li>
        <li v-else>Click the <b>install</b> icon at the right end of the address bar (a screen with a down
          arrow), or open the browser menu and choose <b>Install The Green Buffet</b>
          (in Edge: <b>Apps</b>, then <b>Install this site as an app</b>).</li>
        <li>It gets its own window and a shortcut in the Start menu or Dock. The till computer can open it
          when it starts.</li>
      </ol>

      <div v-if="qr" class="scan">
        <img :src="qr" width="160" height="160" alt="Code to open this page on a phone" />
        <div>
          <b>On a phone?</b>
          <span>Point the phone's camera at this code to open this page there, then follow the steps for
            that phone. When using the public HTTPS site, a normal internet connection is sufficient. For a private local address, connect to the restaurant's network.</span>
          <code>{{ phoneAddress }}</code>
          <small v-if="others.length" class="muted">Other addresses of this computer: {{ others.join(', ') }}</small>
          <small v-if="!phoneCanInstall" class="warn-text">This address starts with http, so the phone can use
            the system in its browser but cannot install it as an app. Installing needs an https address.</small>
        </div>
      </div>

      <ul class="gets">
        <li><b>Full screen.</b> No address bar, more room for the till and the kitchen board.</li>
        <li><b>Offline cash operations where approved.</b> Previously authorized staff can continue supported cash operations under the restaurant's offline rules; pending sales synchronize when connected.</li>
        <li><b>Safe updates.</b> New versions are downloaded when connected and applied without interrupting an open sale.</li>
        <li><b>Same sign-in.</b> Each person still signs in with their own account.</li>
      </ul>

      <RouterLink :to="back" class="back">{{ session.signedIn.value ? 'Back to the system' : 'Back to sign in' }}</RouterLink>
    </div>
  </main>
</template>

<style scoped>
.screen { min-height: 100vh; min-height: 100dvh; display: grid; place-items: center; padding: 1.5rem 1rem;
  background: radial-gradient(circle at 18% 12%, var(--leaf) 0, transparent 46%), var(--cream); }
.card { width: min(560px, 100%); background: var(--paper); color: var(--ink); border: 1px solid var(--line);
  border-radius: 20px; padding: 1.5rem clamp(1rem, 4vw, 1.75rem); display: grid; gap: .8rem; box-shadow: var(--shadow); }
.logo { width: 156px; height: auto; box-sizing: border-box; background: #F7F5EF; padding: 6px 8px; border-radius: 12px; }
h1 { font-size: clamp(1.35rem, 5vw, 1.7rem); font-weight: 900; margin: 0; color: var(--brown); letter-spacing: -.02em; }
.lead { margin: 0; color: var(--muted); }
.state { display: flex; gap: .65rem; align-items: flex-start; padding: .75rem .9rem; border-radius: 12px; }
.state > div { display: grid; gap: .2rem; }
.state.good { background: var(--ok-soft); color: var(--ink); }
.state.warn { background: var(--warn-soft); color: var(--ink); }
.state :deep(svg) { flex: none; margin-top: .1rem; }
code { overflow-wrap: anywhere; font-size: .85rem; }
.go { display: inline-flex; align-items: center; justify-content: center; gap: .5rem; min-height: 52px; border: 0;
  border-radius: 999px; background: var(--green); color: var(--green-ink); font-weight: 800; font-size: 1.05rem; cursor: pointer; }
.note { margin: 0; font-weight: 600; }
.tabs { display: grid; grid-template-columns: repeat(3, 1fr); gap: .3rem; background: var(--leaf-soft); padding: .3rem;
  border-radius: 14px; }
.tabs button { min-height: 44px; border: 0; border-radius: 10px; background: transparent; color: var(--ink);
  font-weight: 700; font-size: clamp(.8rem, 3.4vw, .95rem); cursor: pointer; padding: .3rem .4rem; line-height: 1.2; }
.tabs button.on { background: var(--paper); box-shadow: var(--shadow); color: var(--green-deep); }
.steps { margin: 0; padding-left: 1.3rem; display: grid; gap: .55rem; line-height: 1.45; }
.scan { display: flex; gap: 1rem; align-items: center; padding: .9rem; border: 1px dashed var(--line); border-radius: 14px; }
.scan img { flex: none; background: #fff; border-radius: 8px; padding: 4px; }
.scan div { display: grid; gap: .3rem; }
.warn-text { color: var(--warn); font-weight: 600; }
.muted { color: var(--muted); }
.gets { margin: 0; padding: .9rem 1rem .9rem 2rem; background: var(--leaf-soft); border-radius: 14px; display: grid; gap: .4rem;
  font-size: .92rem; }
.back { text-align: center; color: var(--green-deep); font-weight: 700; }
@media (max-width: 480px) {
  .scan { flex-direction: column; text-align: center; }
}
</style>
