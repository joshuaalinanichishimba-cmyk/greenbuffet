<!--
  "Install the app" banner (1.42.0): shown on the sign-in page and at the top
  of every screen until the system is installed on this device, or the person
  taps Not now (then hidden for 14 days on this device).

  Where the browser offers its own install prompt (Chrome, Edge, Samsung
  Internet), Install opens it in one tap. Where it does not (Safari on iPhone
  and iPad, or a browser that has not offered it yet), the button opens the
  install page with the steps for that device.
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import Icon from './Icon.vue'
import mark from '../assets/logo-mark.png'
import { install } from '../services/install'

const props = withDefaults(defineProps<{ compact?: boolean }>(), { compact: false })
const router = useRouter()
const KEY = 'gb.install.later'
const DAYS = 14

function laterUntil(): number {
  try { return Number(localStorage.getItem(KEY) || 0) } catch { return 0 }
}
const hidden = ref(laterUntil() > Date.now())
const note = ref('')

const show = computed(() => !install.installed.value && install.secure && !hidden.value)
const where = computed(() => (install.platform === 'iphone' ? 'iPhone or iPad'
  : install.platform === 'android' ? 'phone' : 'computer'))

async function go() {
  if (install.canPrompt.value) {
    const outcome = await install.prompt()
    note.value = outcome === 'accepted' ? 'Installed. Open Green Buffet from your home screen or apps.' : ''
    return
  }
  router.push('/install')
}

function later() {
  try { localStorage.setItem(KEY, String(Date.now() + DAYS * 86_400_000)) } catch { /* private mode */ }
  hidden.value = true
}
</script>

<template>
  <aside v-if="show" class="install-banner" :class="{ compact: props.compact }" aria-label="Install the app">
    <img :src="mark" alt="" width="40" height="31" class="mark" />
    <div class="text">
      <b>Install Green Buffet on this {{ where }}</b>
      <span v-if="!note">Opens from your home screen like an app, full screen, and keeps working for cash sales when the internet drops.</span>
      <span v-else role="status">{{ note }}</span>
    </div>
    <div class="acts">
      <button type="button" class="install" @click="go">
        <Icon name="down" :size="18" /> {{ install.canPrompt.value ? 'Install' : 'Show me how' }}
      </button>
      <button type="button" class="later" @click="later">Not now</button>
    </div>
  </aside>
</template>

<style scoped>
.install-banner { display: grid; grid-template-columns: auto 1fr auto; gap: .5rem .85rem; align-items: center;
  padding: .75rem .9rem; border-radius: 14px; border: 1px solid color-mix(in srgb, var(--green) 35%, var(--line));
  background: linear-gradient(135deg, var(--leaf-soft), var(--paper)); color: var(--ink); }
.mark { width: 40px; height: auto; background: #F7F5EF; border-radius: 10px; padding: 5px; box-sizing: content-box; }
.text { display: grid; gap: .15rem; min-width: 0; }
.text b { font-size: .95rem; }
.text span { font-size: .84rem; color: var(--muted); line-height: 1.4; }
.acts { display: flex; gap: .4rem; align-items: center; }
.install { display: inline-flex; align-items: center; gap: .35rem; min-height: 42px; padding: 0 1rem; border: 0; border-radius: 999px;
  background: var(--green); color: var(--green-ink); font: inherit; font-weight: 800; cursor: pointer; white-space: nowrap; }
.later { min-height: 42px; padding: 0 .6rem; border: 0; background: none; color: var(--muted); font: inherit; font-weight: 600;
  cursor: pointer; }
.install:focus-visible, .later:focus-visible { outline: 3px solid color-mix(in srgb, var(--green) 45%, transparent); outline-offset: 2px; }
.compact .text span { display: none; }
@media (max-width: 640px) {
  .install-banner { grid-template-columns: auto 1fr; }
  .acts { grid-column: 1 / -1; }
  .install { flex: 1; justify-content: center; }
}
</style>
