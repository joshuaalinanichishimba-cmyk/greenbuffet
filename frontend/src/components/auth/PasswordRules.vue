<!--
  The new-password checklist, checked as the person types: the same rules
  the server enforces (core/security.password_problem), plus whether the two
  boxes match and a rough strength bar. The server still has the final word
  (it also refuses common passwords), so this only helps; it never decides.
-->
<script setup lang="ts">
import { computed, watch } from 'vue'
import Icon from '../Icon.vue'

const props = defineProps<{ password: string; confirm: string; email?: string; name?: string; id?: string }>()
const valid = defineModel<boolean>('valid', { default: false })

const rules = computed(() => {
  const p = props.password
  const low = p.toLowerCase()
  const local = (props.email ?? '').split('@')[0].toLowerCase()
  const first = ((props.name ?? '').split(/\s+/)[0] || '').toLowerCase()
  return [
    { key: 'len', ok: p.length >= 10, text: 'At least 10 characters' },
    { key: 'vary', ok: p.length > 0 && new Set(low).size >= 4, text: 'Not a repeated or easy pattern' },
    { key: 'email', ok: p.length > 0 && !(local.length >= 4 && low.includes(local)), text: 'Does not contain your email address' },
    { key: 'name', ok: p.length > 0 && !(first.length >= 3 && low.includes(first)), text: 'Does not contain your name' },
    { key: 'match', ok: p.length > 0 && p === props.confirm, text: 'Both passwords match' },
  ]
})

// Length counts most; mixing kinds of character adds a little.
const strength = computed(() => {
  const p = props.password
  if (!p) return 0
  let score = Math.min(p.length, 20) / 4                       // up to 5
  score += [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/, /\s/].filter((r) => r.test(p)).length * 0.6
  if (new Set(p.toLowerCase()).size < 4) score = Math.min(score, 1)
  return Math.max(1, Math.min(4, Math.floor(score / 2)))
})
const label = computed(() => ['', 'Weak', 'Fair', 'Good', 'Strong'][strength.value])

watch(rules, (r) => { valid.value = r.every((x) => x.ok) }, { immediate: true })
</script>

<template>
  <div :id="id" class="rules" aria-live="polite">
    <div class="meter" :data-level="strength" role="img" :aria-label="password ? `Password strength: ${label}` : 'Password strength: not entered'">
      <span v-for="n in 4" :key="n" :class="{ on: n <= strength }" />
      <b>{{ password ? label : 'Strength' }}</b>
    </div>
    <ul>
      <li v-for="r in rules" :key="r.key" :class="{ ok: r.ok }">
        <Icon :name="r.ok ? 'check' : 'minus'" :size="14" />
        <span>{{ r.text }}<span class="sr">{{ r.ok ? ' (done)' : ' (not yet)' }}</span></span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.rules { display: grid; gap: .45rem; font-size: .84rem; }
.meter { display: grid; grid-template-columns: repeat(4, 1fr) auto; gap: .3rem; align-items: center; }
.meter span { height: 5px; border-radius: 3px; background: var(--line); }
.meter b { font-weight: 600; color: var(--muted); padding-left: .35rem; min-width: 4.5em; text-align: right; }
.meter[data-level="1"] span.on { background: var(--danger); }
.meter[data-level="2"] span.on { background: var(--warn); }
.meter[data-level="3"] span.on, .meter[data-level="4"] span.on { background: var(--green); }
ul { list-style: none; margin: 0; padding: 0; display: grid; gap: .2rem; }
li { display: flex; align-items: center; gap: .4rem; color: var(--muted); }
li.ok { color: var(--green-deep); }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
