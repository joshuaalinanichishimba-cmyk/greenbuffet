<!--
  Sign-in help (1.49.0): quick sign-in, trusted devices, the screen lock and
  "Confirm that it is you", in plain words, with steps for the device in hand.
  Open to everyone, signed in or not. These features apply to owners,
  managers, accountants, business analysts and IT administrators; cashier and
  kitchen sign-in is unchanged.
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import AuthLayout from '../components/auth/AuthLayout.vue'
import { install } from '../services/install'
import { session } from '../stores/session'

type Device = 'iphone' | 'android' | 'windows' | 'mac'
const guess = (): Device => {
  if (install.platform === 'iphone') return 'iphone'
  if (install.platform === 'android') return 'android'
  return /Mac/i.test(navigator.userAgent) ? 'mac' : 'windows'
}
const device = ref<Device>(guess())
const back = computed(() => (session.signedIn.value ? '/profile/security' : '/login'))
const labels: Record<Device, string> = { iphone: 'iPhone or iPad', android: 'Android phone', windows: 'Windows computer', mac: 'Mac' }
</script>

<template>
  <AuthLayout title="Signing in, made simpler" lead="Quick sign-in, trusted devices and the screen lock, explained."
              :back="{ label: 'Back', to: back }">
    <p class="muted-note">For owners, managers, accountants, business analysts and IT administrators. Cashier and kitchen
      sign-in has not changed.</p>

    <section>
      <h2>Quick sign-in</h2>
      <p>Quick sign-in lets you use your device’s fingerprint, Face ID or screen-lock PIN instead of waiting for an
        email code. Your fingerprint or face is checked by your own device and is never sent to Green Buffet; the
        system only receives a secure confirmation that it was you.</p>
      <p>Set it up under <b>My profile → Security → Set up quick sign-in</b>, once on each device you use.</p>

      <div class="tabs" role="tablist" aria-label="Your device">
        <button v-for="(label, key) in labels" :key="key" type="button" role="tab" :aria-selected="device === key"
                :class="{ on: device === key }" @click="device = key">{{ label }}</button>
      </div>
      <ol v-if="device === 'iphone'">
        <li>Make sure Face ID or Touch ID and a passcode are on (Settings → Face ID &amp; Passcode).</li>
        <li>Open Green Buffet in Safari, or from the app you installed on the home screen.</li>
        <li>Choose <b>Set up quick sign-in</b> and confirm with your face or finger when asked.</li>
        <li>If iCloud Keychain is on, the same quick sign-in can also work on your other Apple devices.</li>
      </ol>
      <ol v-else-if="device === 'android'">
        <li>Make sure the phone has a screen lock (fingerprint, face or PIN) in Settings → Security.</li>
        <li>Open Green Buffet in Chrome, or from the app you installed.</li>
        <li>Choose <b>Set up quick sign-in</b> and confirm with your fingerprint, face or PIN.</li>
        <li>It is saved in your Google Password Manager on that phone.</li>
      </ol>
      <ol v-else-if="device === 'windows'">
        <li>Set up Windows Hello (Settings → Accounts → Sign-in options): fingerprint, face or a PIN.</li>
        <li>Open Green Buffet in Edge or Chrome.</li>
        <li>Choose <b>Set up quick sign-in</b> and confirm with Windows Hello.</li>
      </ol>
      <ol v-else>
        <li>Make sure Touch ID or your Mac password is set up (System Settings → Touch ID &amp; Password).</li>
        <li>Open Green Buffet in Safari or Chrome.</li>
        <li>Choose <b>Set up quick sign-in</b> and confirm with Touch ID or your Mac password.</li>
      </ol>
    </section>

    <section>
      <h2>Trust this device</h2>
      <p>When you sign in on your own phone or computer you can tick <b>Trust this device</b>. You still type your
        password, but you will not be asked for an email code on that device for the number of days the owners have
        set (at most 30). Never tick it on a shared till or a public computer: shared tills are never remembered.</p>
      <p>A remembered device is forgotten early if you change or reset your password, your email changes, your role
        changes, your account is suspended, or you remove it under <b>My profile → Security → My devices</b>.</p>
    </section>

    <section>
      <h2>The screen lock</h2>
      <p>If you leave your screen alone for a while (15 minutes for most management accounts, 10 for IT), it locks
        instead of signing you out. A minute before, you are asked “Are you still working?”. Your work stays open
        behind the lock. Unlock with quick sign-in or your password. You can lock it yourself at any time from your
        name in the top bar → <b>Lock screen</b>. After 12 hours without use you will need to sign in again.</p>
    </section>

    <section>
      <h2>“Confirm that it is you”</h2>
      <p>Before important changes (roles and permissions, security settings, owner approvals, backups, high-risk IT
        repairs, removing a quick sign-in) you may be asked to confirm it is you, even on a trusted device. Use quick
        sign-in, or your password and an emailed code. It lasts a few minutes.</p>
    </section>

    <section>
      <h2>Questions</h2>
      <dl>
        <dt>Does Green Buffet store my fingerprint or face?</dt>
        <dd>No. It never leaves your device.</dd>
        <dt>I got a new phone.</dt>
        <dd>Sign in with your email and password, then set up quick sign-in again. Remove the old phone under My devices.</dd>
        <dt>My phone was lost or stolen.</dt>
        <dd>Sign in on another device and remove the lost one under My profile → Security, then change your password.
          If you cannot sign in, ask an owner to help recover your account.</dd>
        <dt>Quick sign-in does not appear.</dt>
        <dd>Your device needs a screen lock, and the browser must support it. You can always sign in with your email and password.</dd>
        <dt>I received a security email I did not expect.</dt>
        <dd>Change your password straight away and tell an owner.</dd>
      </dl>
    </section>
  </AuthLayout>
</template>

<style scoped>
section { display: grid; gap: .45rem; margin-top: 1rem; }
h2 { font-size: 1.05rem; margin: 0; }
p, li, dd { line-height: 1.5; font-size: .95rem; }
ol { margin: 0; padding-left: 1.2rem; display: grid; gap: .3rem; }
.tabs { display: flex; flex-wrap: wrap; gap: .35rem; }
.tabs button { min-height: 40px; padding: 0 .8rem; border-radius: 9px; border: 1px solid var(--line);
  background: var(--paper); color: var(--ink); font: inherit; font-weight: 600; cursor: pointer; }
.tabs button.on { background: var(--leaf-soft); border-color: var(--green); color: var(--green-deep); }
dt { font-weight: 700; margin-top: .5rem; }
dd { margin: .15rem 0 0; }
</style>
