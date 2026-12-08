<!--
  A password box with its own Show / Hide button. The button is a real
  button with aria-pressed, so it works with the keyboard and screen readers.
-->
<script setup lang="ts">
import { ref } from 'vue'
import Icon from '../Icon.vue'

const props = withDefaults(defineProps<{
  id: string
  label: string
  autocomplete?: string
  invalid?: boolean
  describedby?: string
  autofocus?: boolean
}>(), { autocomplete: 'current-password' })
const model = defineModel<string>({ required: true })
const shown = ref(false)
const box = ref<HTMLInputElement | null>(null)
defineExpose({ focus: () => box.value?.focus() })
void props
</script>

<template>
  <div class="field">
    <label :for="id">{{ label }}</label>
    <div class="pw">
      <input :id="id" ref="box" v-model="model" class="in" :type="shown ? 'text' : 'password'"
             :autocomplete="autocomplete" :aria-invalid="invalid ? 'true' : undefined"
             :aria-describedby="describedby" :autofocus="autofocus" required spellcheck="false" autocapitalize="off" />
      <button type="button" class="toggle" :aria-pressed="shown" :aria-controls="id"
              :aria-label="shown ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`" @click="shown = !shown">
        <Icon :name="shown ? 'eyeOff' : 'eye'" :size="18" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.field { display: grid; gap: .3rem; }
label { font-weight: 600; font-size: .9rem; color: var(--ink); }
.pw { position: relative; }
.in {
  min-height: 46px; padding: .6rem 3rem .6rem .8rem; border-radius: 10px; border: 1.5px solid var(--line);
  background: var(--paper); color: var(--ink); font: inherit; width: 100%; box-sizing: border-box;
}
.in:focus { outline: none; border-color: var(--green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 25%, transparent); }
.in[aria-invalid="true"] { border-color: var(--danger); }
.toggle {
  position: absolute; right: 2px; top: 50%; transform: translateY(-50%); width: 44px; height: 42px;
  display: grid; place-items: center; background: none; border: 0; border-radius: 8px; color: var(--muted); cursor: pointer;
}
.toggle:hover { color: var(--ink); }
.toggle:focus-visible { outline: 3px solid color-mix(in srgb, var(--green) 45%, transparent); }
</style>
