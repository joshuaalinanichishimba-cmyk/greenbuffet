<!--
  The frame every signed-out (and first-sign-in) screen shares: the logo, an
  optional back link at the top left, one heading, a short line under it,
  the content, and a quiet footer. One layout, so sign in, forgot password,
  check your inbox, reset and the temporary-password change look like one
  product and fit a phone without scrolling.
-->
<script setup lang="ts">
import { RouterLink } from 'vue-router'
import logo from '../../assets/logo-full.png'
import Icon from '../Icon.vue'

defineProps<{
  title: string
  lead?: string
  back?: { to?: string; label: string }
  icon?: string
}>()
const emit = defineEmits<{ back: [] }>()
</script>

<template>
  <div class="auth-screen">
    <main class="auth-card" :aria-labelledby="'auth-title'">
      <div class="auth-top">
        <RouterLink v-if="back?.to" :to="back.to" class="auth-back"><Icon name="back" :size="18" /> {{ back.label }}</RouterLink>
        <button v-else-if="back" type="button" class="auth-back" @click="emit('back')"><Icon name="back" :size="18" /> {{ back.label }}</button>
        <img :src="logo" alt="The Green Buffet" class="auth-logo" width="132" height="44" />
      </div>
      <div v-if="icon" class="auth-icon" aria-hidden="true"><Icon :name="icon" :size="26" /></div>
      <h1 id="auth-title" tabindex="-1">{{ title }}</h1>
      <p v-if="lead" class="auth-lead">{{ lead }}</p>
      <slot />
    </main>
    <footer class="auth-footer">
      <span><Icon name="lock" :size="14" /> Secure staff access</span>
      <span>© The Green Buffet</span>
      <slot name="footer" />
    </footer>
  </div>
</template>

<style scoped>
.auth-screen {
  min-height: 100dvh; display: grid; grid-template-rows: 1fr auto; justify-items: center; align-items: center;
  padding: 1rem 1rem .75rem; background: var(--cream); gap: .75rem;
}
.auth-card {
  width: min(420px, 100%); background: var(--paper); color: var(--ink); border: 1px solid var(--line);
  border-radius: 16px; padding: 1.5rem 1.4rem 1.4rem; display: grid; gap: .6rem;
  box-shadow: 0 1px 2px rgba(20, 50, 25, .05), 0 12px 32px -20px rgba(20, 50, 25, .35);
}
.auth-top { display: flex; align-items: center; justify-content: space-between; gap: .75rem; min-height: 44px; }
.auth-top .auth-logo { margin-left: auto; }
.auth-logo { width: 132px; height: auto; box-sizing: border-box; background: #F7F5EF; padding: 5px 7px; border-radius: 10px; }
.auth-back {
  display: inline-flex; align-items: center; gap: .25rem; min-height: 44px; padding: 0 .25rem 0 0;
  background: none; border: 0; color: var(--green-deep); font: inherit; font-weight: 600; font-size: .92rem;
  text-decoration: none; cursor: pointer;
}
.auth-back:focus-visible { outline: 3px solid color-mix(in srgb, var(--green) 45%, transparent); outline-offset: 2px; border-radius: 8px; }
.auth-icon {
  width: 52px; height: 52px; border-radius: 14px; display: grid; place-items: center; margin-top: .25rem;
  background: var(--leaf-soft); color: var(--green-deep);
}
h1 { font-size: 1.45rem; font-weight: 800; line-height: 1.2; margin: .25rem 0 0; color: var(--ink); letter-spacing: -.01em; }
.auth-lead { margin: 0 0 .2rem; color: var(--muted); font-size: .95rem; line-height: 1.45; }
.auth-footer { display: flex; flex-wrap: wrap; justify-content: center; gap: .35rem 1rem; color: var(--muted); font-size: .78rem; }
.auth-footer span { display: inline-flex; align-items: center; gap: .3rem; }

/* Shared form parts for the screens that use this layout. */
:slotted(form) { display: grid; gap: .6rem; }
:slotted(.field) { display: grid; gap: .3rem; }
:slotted(.field > label), :slotted(label.lbl) { font-weight: 600; font-size: .9rem; color: var(--ink); }
:slotted(input.in) {
  min-height: 46px; padding: .6rem .8rem; border-radius: 10px; border: 1.5px solid var(--line);
  background: var(--paper); color: var(--ink); font: inherit; width: 100%; box-sizing: border-box;
}
:slotted(input.in:focus) { outline: none; border-color: var(--green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 25%, transparent); }
:slotted(input.in[aria-invalid="true"]) { border-color: var(--danger); }
:slotted(.field-msg) { margin: 0; font-size: .82rem; color: var(--danger); }
:slotted(.primary) {
  min-height: 48px; border: 0; border-radius: 12px; background: var(--green); color: var(--green-ink);
  font: inherit; font-weight: 700; font-size: 1rem; cursor: pointer; display: inline-flex; align-items: center;
  justify-content: center; gap: .5rem; width: 100%;
}
:slotted(.primary:disabled) { opacity: .6; cursor: not-allowed; }
:slotted(.secondary) {
  min-height: 46px; border: 1.5px solid var(--line); border-radius: 12px; background: var(--paper); color: var(--ink);
  font: inherit; font-weight: 600; cursor: pointer; width: 100%; text-decoration: none; display: inline-flex;
  align-items: center; justify-content: center; gap: .4rem;
}
:slotted(.secondary:disabled) { opacity: .6; cursor: not-allowed; }
:slotted(.linkish) { background: none; border: 0; padding: 0; font: inherit; font-weight: 600; color: var(--green-deep); text-decoration: underline; cursor: pointer; }
:slotted(.alert) { margin: 0; padding: .6rem .8rem; border-radius: 10px; font-size: .9rem; display: flex; gap: .5rem; align-items: flex-start; }
:slotted(.alert.error) { background: color-mix(in srgb, var(--danger) 10%, var(--paper)); color: var(--danger); }
:slotted(.alert.info) { background: var(--leaf-soft); color: var(--green-deep); }
:slotted(.alert.warn) { background: var(--warn-soft); color: var(--warn); }
:slotted(.muted-note) { margin: 0; color: var(--muted); font-size: .85rem; line-height: 1.45; }
:slotted(.spinner) { width: 16px; height: 16px; border-radius: 50%; border: 2px solid currentColor; border-right-color: transparent; animation: spin .8s linear infinite; }
:slotted(details.help) { font-size: .88rem; color: var(--muted); border-top: 1px solid var(--line); padding-top: .5rem; }
:slotted(details.help summary) { cursor: pointer; color: var(--ink); font-weight: 600; min-height: 36px; display: flex; align-items: center; }
:slotted(details.help ul) { margin: .2rem 0 0; padding-left: 1.1rem; display: grid; gap: .25rem; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { :slotted(.spinner) { animation-duration: 2s; } }
</style>
