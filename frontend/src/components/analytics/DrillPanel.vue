<!--
  The records behind a figure, in a panel over the analytics screen: the
  orders of an hour, the refunds of a period, the lines of an account. Paged,
  50 at a time, with the total of the money column where there is one.
-->
<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ApiError, api } from '../../services/api'
import { fmt } from './format'

const props = defineProps<{ link: string; filters: Record<string, string> }>()
const emit = defineEmits<{ close: [] }>()

interface Result { rows: Record<string, unknown>[]; total: number; page: number; pages: number; sum_ngwee: number | null;
  columns: { key: string; label: string; unit: string }[]; title: string }
const data = ref<Result | null>(null)
const error = ref('')
const page = ref(1)
const NAMES: Record<string, string> = { orders: 'Orders', refunds: 'Refunds', pending: 'Payments waiting for confirmation',
  journal: 'Journal lines', expenses: 'Spending records', stock: 'Stock movements', purchases: 'Deliveries' }
const kind = props.link.split('?')[0]

async function load() {
  error.value = ''
  const [k, query = ''] = props.link.split('?')
  const params = new URLSearchParams(query)
  for (const [key, value] of Object.entries(props.filters)) if (!params.has(key) && value) params.set(key, value)
  params.set('page', String(page.value))
  try {
    data.value = await api.get<Result>(`/analytics/drill/${k}?${params.toString()}`)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the records.'
  }
}
watch(page, load)
onMounted(load)
</script>

<template>
  <div class="scrim" role="dialog" aria-modal="true" :aria-label="NAMES[kind] ?? 'Records'" @click.self="emit('close')">
    <div class="panel">
      <header>
        <div>
          <h3>{{ data?.title || NAMES[kind] || 'Records' }}</h3>
          <p v-if="data" class="muted">
            {{ data.total }} record{{ data.total === 1 ? '' : 's' }}<template v-if="data.sum_ngwee !== null"> · total {{ fmt(data.sum_ngwee, 'ngwee') }}</template>
          </p>
        </div>
        <button class="btn-quiet btn-small" @click="emit('close')">Close</button>
      </header>
      <p v-if="error" class="error">{{ error }}</p>
      <div v-else-if="!data" class="muted">Loading…</div>
      <div v-else-if="!data.rows.length" class="muted">No records.</div>
      <div v-else class="wrap">
        <table>
          <thead><tr><th v-for="c in data.columns" :key="c.key" :class="{ num: c.unit === 'ngwee' || c.unit === 'qty' }">{{ c.label }}</th></tr></thead>
          <tbody>
            <tr v-for="(r, i) in data.rows" :key="i">
              <td v-for="c in data.columns" :key="c.key" :class="{ num: c.unit === 'ngwee' || c.unit === 'qty' }">
                <RouterLink v-if="c.key === data.columns[0].key && r.link" :to="String(r.link)">{{ fmt(r[c.key], c.unit) }}</RouterLink>
                <template v-else>{{ fmt(r[c.key], c.unit) }}</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <footer v-if="data && data.pages > 1">
        <button class="btn-quiet btn-small" :disabled="page <= 1" @click="page--">Previous</button>
        <span class="muted">Page {{ data.page }} of {{ data.pages }}</span>
        <button class="btn-quiet btn-small" :disabled="page >= data.pages" @click="page++">Next</button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.scrim { position: fixed; inset: 0; background: rgba(10, 25, 15, .45); z-index: 60; display: flex; justify-content: flex-end; }
.panel { background: var(--cream); width: min(860px, 100%); height: 100%; overflow: auto; padding: 1rem 1.1rem; box-shadow: var(--shadow); }
header { display: flex; justify-content: space-between; gap: 1rem; align-items: flex-start; margin-bottom: .6rem; }
h3 { margin: 0; }
header p { margin: .2rem 0 0; }
.wrap { overflow-x: auto; background: var(--paper); border: 1px solid var(--line); border-radius: var(--radius); }
table { width: 100%; border-collapse: collapse; font-size: .84rem; }
th, td { text-align: left; padding: .45rem .6rem; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); white-space: nowrap; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
footer { display: flex; gap: .8rem; align-items: center; justify-content: center; margin-top: .8rem; }
</style>
