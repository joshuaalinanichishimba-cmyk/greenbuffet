<!--
  An analytics table: sortable by any column, numbers right-aligned, money
  and quantities formatted from their raw units, "—" for not available. Rows
  open their records when the section gave a drill link.
-->
<script setup lang="ts">
import { computed, ref } from 'vue'
import { fillDrill, fmt } from './format'

interface Col { key: string; label: string; unit: string }
const props = defineProps<{ table: { title: string; columns: Col[]; rows: Record<string, unknown>[]; note?: string; drill?: string | null } }>()
const emit = defineEmits<{ drill: [string] }>()
const sortKey = ref('')
const desc = ref(true)
const limit = ref(25)
const NUM = ['ngwee', 'percent', 'count', 'minutes', 'qty', 'ratio', 'hours', 'tenths_percent']

const rows = computed(() => {
  const r = [...props.table.rows]
  if (sortKey.value) {
    r.sort((a, b) => {
      const x = a[sortKey.value], y = b[sortKey.value]
      if (x === null || x === undefined) return 1
      if (y === null || y === undefined) return -1
      const cmp = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y))
      return desc.value ? -cmp : cmp
    })
  }
  return r
})
function sort(k: string) {
  if (sortKey.value === k) desc.value = !desc.value
  else { sortKey.value = k; desc.value = true }
}
function open(r: Record<string, unknown>) {
  if (props.table.drill) emit('drill', fillDrill(props.table.drill, r))
}
</script>

<template>
  <section class="dt">
    <h3>{{ table.title }}</h3>
    <p v-if="table.note" class="note">{{ table.note }}</p>
    <div v-if="!table.rows.length" class="empty">Nothing to show for this period.</div>
    <div v-else class="wrap">
      <table>
        <thead>
          <tr>
            <th v-for="c in table.columns" :key="c.key" :class="{ num: NUM.includes(c.unit) }" :aria-sort="sortKey === c.key ? (desc ? 'descending' : 'ascending') : 'none'">
              <button @click="sort(c.key)">{{ c.label }}<span v-if="sortKey === c.key" aria-hidden="true">{{ desc ? ' ↓' : ' ↑' }}</span></button>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in rows.slice(0, limit)" :key="i" :class="{ link: table.drill }" @click="open(r)">
            <td v-for="c in table.columns" :key="c.key" :class="{ num: NUM.includes(c.unit) }">{{ fmt(r[c.key], c.unit) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <button v-if="rows.length > limit" class="more" @click="limit += 50">Show more ({{ rows.length - limit }} left)</button>
  </section>
</template>

<style scoped>
.dt { background: var(--paper); border: 1px solid var(--line); border-radius: var(--radius); padding: .9rem 1rem; min-width: 0; }
h3 { margin: 0 0 .3rem; font-size: 1rem; }
.note { margin: 0 0 .5rem; font-size: .78rem; color: var(--muted); }
.wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: .84rem; }
th, td { text-align: left; padding: .4rem .5rem; border-bottom: 1px solid var(--line); vertical-align: top; }
th { white-space: nowrap; }
th button { border: 0; background: none; font: inherit; font-weight: 700; color: var(--muted); cursor: pointer; padding: 0; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
tr.link { cursor: pointer; }
tr.link:hover td { background: var(--leaf-soft); }
.empty { color: var(--muted); font-size: .9rem; padding: .8rem 0; }
.more { margin-top: .5rem; border: 0; background: none; color: var(--green-deep); font-weight: 700; cursor: pointer; min-height: 32px; }
</style>
