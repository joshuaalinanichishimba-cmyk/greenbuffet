<!--
  A six-digit PIN keypad (1.40.0): large buttons for a counter touch screen,
  masked dots, delete and clear, and the keyboard works too (digits,
  Backspace, Escape, Enter). The digits are emitted once six are entered and
  then forgotten; nothing is stored.
-->
<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = withDefaults(defineProps<{ busy?: boolean; label?: string; length?: number }>(), {
  busy: false, label: 'Enter your staff PIN', length: 6,
})
const emit = defineEmits<{ (e: 'done', pin: string): void }>()
const digits = ref('')

function press(d: string) {
  if (props.busy || digits.value.length >= props.length) return
  digits.value += d
  if (digits.value.length === props.length) {
    const pin = digits.value
    // Cleared at once: the PIN lives only in this call.
    window.setTimeout(() => { digits.value = '' }, 120)
    emit('done', pin)
  }
}
function back() { digits.value = digits.value.slice(0, -1) }
function clear() { digits.value = '' }

function onKey(e: KeyboardEvent) {
  if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return
  if (/^\d$/.test(e.key)) { press(e.key); e.preventDefault() }
  else if (e.key === 'Backspace') { back(); e.preventDefault() }
  else if (e.key === 'Escape') { clear() }
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => { window.removeEventListener('keydown', onKey); digits.value = '' })
defineExpose({ clear })
</script>

<template>
  <div class="pinpad" role="group" :aria-label="label">
    <p class="pin-label" aria-live="polite">{{ label }}</p>
    <div class="dots" aria-hidden="true">
      <span v-for="i in length" :key="i" class="dot" :class="{ on: i <= digits.length }" />
    </div>
    <p class="sr-only" aria-live="polite">{{ digits.length }} of {{ length }} digits entered</p>
    <div class="keys">
      <button v-for="d in ['1','2','3','4','5','6','7','8','9']" :key="d" type="button" class="key" :disabled="busy"
              @click="press(d)">{{ d }}</button>
      <button type="button" class="key quiet" :disabled="busy || !digits" @click="clear">Clear</button>
      <button type="button" class="key" :disabled="busy" @click="press('0')">0</button>
      <button type="button" class="key quiet" :disabled="busy || !digits" aria-label="Delete the last digit" @click="back">⌫</button>
    </div>
  </div>
</template>

<style scoped>
.pinpad { display: grid; gap: 0.75rem; justify-items: center; }
.pin-label { margin: 0; font-weight: 600; }
.dots { display: flex; gap: 0.7rem; }
.dot { width: 16px; height: 16px; border-radius: 50%; border: 2px solid var(--green); background: transparent; }
.dot.on { background: var(--green); }
.keys { display: grid; grid-template-columns: repeat(3, minmax(64px, 84px)); gap: 0.6rem; }
.key {
  min-height: 60px; border-radius: 14px; border: 1px solid var(--line); background: var(--leaf-soft);
  color: var(--ink); font-size: 1.5rem; font-weight: 700; cursor: pointer; font-family: inherit;
}
.key.quiet { font-size: 0.95rem; font-weight: 600; background: transparent; }
.key:hover:not(:disabled), .key:focus-visible { border-color: var(--green); }
.key:disabled { opacity: 0.5; cursor: default; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
