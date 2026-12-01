<!--
  One business figure: its value, the comparison, whether the change is good
  for the business (a rise in costs is never shown as good), how it is worked
  out, and a way into the records behind it. Good and bad carry an arrow and a
  word as well as a colour, so colour is never the only signal.
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import Spark from '../Spark.vue'
import { changeText, fmt } from './format'

export interface Kpi {
  key: string; label: string; unit: string; good: string; how: string; source?: string
  value: number | null; previous?: number | null; change?: { absolute: number | null; percent: number | null }
  verdict?: string; drill?: string | null; note?: string; spark?: number[]; restricted?: boolean; forecast?: boolean
}

const props = defineProps<{ kpi: Kpi; compareLabel?: string }>()
const emit = defineEmits<{ drill: [string] }>()
const open = ref(false)
const verdict = computed(() => props.kpi.verdict ?? 'unknown')
const arrow = computed(() => {
  const a = props.kpi.change?.absolute
  return a === null || a === undefined || a === 0 ? '→' : a > 0 ? '▲' : '▼'
})
const word = computed(() => ({ good: 'Better', bad: 'Worse', flat: 'Steady', unknown: '' } as Record<string, string>)[verdict.value])
</script>

<template>
  <article class="kpi" :class="[`v-${verdict}`, { restricted: kpi.restricted }]">
    <header>
      <span class="label">{{ kpi.label }}<span v-if="kpi.forecast" class="tag">Forecast</span></span>
      <button class="how" :aria-expanded="open" :aria-label="`How ${kpi.label} is worked out`" @click="open = !open">?</button>
    </header>
    <div class="value" :class="{ missing: kpi.value === null }">
      {{ kpi.restricted ? 'Restricted' : kpi.value === null ? 'Not available' : fmt(kpi.value, kpi.unit) }}
    </div>
    <div v-if="!kpi.restricted && kpi.change && kpi.previous !== undefined && kpi.previous !== null" class="change">
      <span class="trend">
        <span aria-hidden="true">{{ arrow }}</span> {{ changeText(kpi.change, kpi.unit) }}
        <b v-if="word">· {{ word }}</b>
      </span>
      <span class="was">{{ compareLabel || 'Before' }}: {{ fmt(kpi.previous, kpi.unit) }}</span>
    </div>
    <p v-if="kpi.note" class="note">{{ kpi.note }}</p>
    <div v-if="kpi.spark && kpi.spark.length > 1" class="spark"><Spark :values="kpi.spark.map((v) => Math.max(v, 0))" /></div>
    <div v-if="open" class="explain">
      <p>{{ kpi.how }}</p>
      <p v-if="kpi.source" class="src">From: {{ kpi.source }}</p>
    </div>
    <button v-if="kpi.drill && !kpi.restricted" class="drill" @click="emit('drill', kpi.drill!)">See the records</button>
  </article>
</template>

<style scoped>
.kpi { background: var(--paper); border: 1px solid var(--line); border-radius: var(--radius); padding: .85rem 1rem .8rem;
  display: flex; flex-direction: column; gap: .3rem; min-width: 0; position: relative; overflow: hidden; }
.kpi::before { content: ''; position: absolute; inset: 0 auto 0 0; width: 4px; background: transparent; }
.kpi.v-good::before { background: var(--green); }
.kpi.v-bad::before { background: var(--danger); }
header { display: flex; justify-content: space-between; gap: .5rem; align-items: flex-start; }
.label { font-size: .82rem; color: var(--muted); font-weight: 600; letter-spacing: .01em; }
.tag { margin-left: .4rem; font-size: .7rem; border: 1px dashed var(--muted); border-radius: 999px; padding: 0 .4rem; }
.how { border: 1px solid var(--line); background: transparent; color: var(--muted); border-radius: 50%; width: 24px; height: 24px;
  font-size: .78rem; line-height: 1; cursor: pointer; flex: none; }
.value { font-family: var(--display); font-weight: 700; font-size: 1.45rem; color: var(--ink); font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere; }
.value.missing { font-size: 1rem; color: var(--muted); font-weight: 600; }
.restricted .value { font-size: 1rem; color: var(--muted); }
.change { display: flex; flex-direction: column; gap: .1rem; font-size: .8rem; }
.trend { color: var(--ink); }
.v-good .trend { color: var(--green-deep); }
.v-bad .trend { color: var(--danger); }
.was { color: var(--muted); }
.spark { height: 34px; }
.spark :deep(.kpi-spark) { position: static; display: block; width: 100%; height: 34px; margin: 0; }
.note { margin: 0; font-size: .78rem; color: var(--muted); }
.explain { font-size: .8rem; color: var(--ink); background: var(--leaf-soft); border-radius: 10px; padding: .5rem .6rem; }
.explain p { margin: 0 0 .25rem; }
.src { color: var(--muted); }
.drill { align-self: flex-start; border: 0; background: none; color: var(--green-deep); font-weight: 700; font-size: .8rem;
  padding: .2rem 0; cursor: pointer; text-decoration: underline; text-underline-offset: 3px; min-height: 28px; }
</style>
