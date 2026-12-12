<!--
  Inventory, as the demo lays it out: stock levels with a bar against the
  reorder point, a shopping list worked out from those levels, and every
  movement in and out. Buying in (purchase orders and suppliers) is the
  fourth tab.

  The movements table is the truth. A level is the sum of the movements, and
  a correction is a new movement, never an edit, so the store room always has
  a history that adds up.
-->
<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import PageHead from '../components/PageHead.vue'
import SubNav from '../components/SubNav.vue'
import { ApiError, api, type ShoppingList, type ShoppingRow, type StockLevel, type StockMove } from '../services/api'
import { kwacha, kwachaShort } from '../services/money'
import { COUNTED, entryUnit, fromMilli, packAmount, stockAmount, toMilli, unitName } from '../services/quantities'
import { session } from '../stores/session'

const route = useRoute()
const tab = ref<'levels' | 'shopping' | 'moves'>(route.query.tab === 'shopping' ? 'shopping' : 'levels')

const levels = ref<StockLevel[]>([])
const moves = ref<StockMove[]>([])
const lowOnly = ref(false)
const search = ref('')
type Show = 'all' | 'low' | 'out' | 'fine'
const showing = ref<Show>('all')
const loading = ref(true)
const error = ref('')
const note = ref('')

const mayAdjust = computed(() => session.can('inventory.adjust'))

// What is physically on the shelves. An item counted below zero holds
// nothing, not negative food, so it adds nothing to the value; the warning
// above the table is where a negative belongs.
const value = computed(() => levels.value.reduce((t, r) => t + Math.max(0, r.value_ngwee), 0))
const low = computed(() => levels.value.filter((r) => r.is_low))
const negative = computed(() => levels.value.filter((r) => r.quantity_milli < 0))
/** One plain word for where each item stands. */
function standing(r: StockLevel): { word: string; tone: string; hint: string } {
  if (r.quantity_milli < 0) return { word: 'Check count', tone: 'danger', hint: 'More was used than was counted in' }
  if (r.quantity_milli === 0) return { word: 'Out', tone: 'danger', hint: 'None left' }
  if (r.reorder_milli > 0 && r.quantity_milli <= r.reorder_milli) return { word: 'Running low', tone: 'warn', hint: 'Time to buy more' }
  if (!r.reorder_milli) return { word: 'No warning set', tone: 'neutral', hint: 'Set "Warn me at" to be told when it runs low' }
  return { word: 'Fine', tone: 'ok', hint: '' }
}
const outItems = computed(() => levels.value.filter((r) => r.quantity_milli <= 0))
const lowItems = computed(() => levels.value.filter((r) => r.quantity_milli > 0 && r.reorder_milli > 0 && r.quantity_milli <= r.reorder_milli))
const shown = computed(() => {
  const q = search.value.trim().toLowerCase()
  return levels.value.filter((r) => {
    if (q && !r.name.toLowerCase().includes(q)) return false
    const w = standing(r).word
    if (showing.value === 'low') return w === 'Running low'
    if (showing.value === 'out') return w === 'Out' || w === 'Check count'
    if (showing.value === 'fine') return w === 'Fine' || w === 'No warning set'
    return true
  })
})

// ---- grouped by store-room category ("lines"): Drinks, Meat, Packaging… ----
const catPick = ref<string>(typeof route.query.cat === 'string' ? route.query.cat : '')
const categoryNames = computed(() => {
  const seen = new Map<string, string>()
  for (const r of levels.value) seen.set(r.category_id || '', r.category_name || 'Not grouped yet')
  return [...seen.entries()].sort((a, b) => (a[0] === '' ? 1 : b[0] === '' ? -1 : a[1].localeCompare(b[1])))
})
const groups = computed(() => {
  const out: { id: string; name: string; rows: StockLevel[]; low: number; out: number }[] = []
  for (const [id, name] of categoryNames.value) {
    if (catPick.value && catPick.value !== id && !(catPick.value === 'none' && id === '')) continue
    const rows = shown.value.filter((r) => (r.category_id || '') === id)
    if (!rows.length) continue
    out.push({ id, name, rows,
      low: rows.filter((r) => standing(r).word === 'Running low').length,
      out: rows.filter((r) => r.quantity_milli <= 0).length })
  }
  return out
})

/** How full the bar is: on hand against twice the reorder point. */
function fill(row: StockLevel) {
  const top = Math.max(row.reorder_milli * 2, row.quantity_milli, 1)
  return `${Math.max(0, Math.min(100, (row.quantity_milli / top) * 100))}%`
}
function marker(row: StockLevel) {
  const top = Math.max(row.reorder_milli * 2, row.quantity_milli, 1)
  return `${(row.reorder_milli / top) * 100}%`
}

// ---- the shopping list, kept on the server so everyone sees the same one ----
const list = ref<ShoppingList>({ items: [], suggestions: [], estimate_ngwee: 0 })
const mayShop = computed(() => session.can('inventory.adjust') || session.can('purchases.manage'))
const shopBusy = ref(false)
const adding = reactive({ open: false, pick: '', name: '', amount: '', unitText: '', note: '' })
const pickedLevel = computed(() => levels.value.find((r) => r.ingredient_id === adding.pick) ?? null)

async function loadShopping() {
  list.value = await api.shopping()
}
async function shop(run: () => Promise<ShoppingList>, done = '') {
  shopBusy.value = true
  error.value = ''
  try {
    list.value = await run()
    if (done) note.value = done
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not change the list.'
  } finally {
    shopBusy.value = false
  }
}
/** The amount a person types for a stock item: whole units, or kg and litres as they are. */
function typedToMilli(unit: string, typed: string | number): number | null {
  const text = String(typed ?? '').trim()
  const v = Number(text)
  if (!text || !Number.isFinite(v) || v <= 0) return null
  return Math.round(v * 1000)
}
function startAdding(ingredientId = '') {
  Object.assign(adding, { open: true, pick: ingredientId, name: '', amount: '', unitText: '', note: '' })
}
async function saveAdding() {
  const lvl = pickedLevel.value
  if (adding.pick && lvl) {
    let milli = typedToMilli(lvl.unit, adding.amount)
    if (milli === null) { error.value = 'Say how much to buy.'; return }
    if (addInPacks.value && lvl.pack_size_milli > 1000) milli = Math.round((milli / 1000) * lvl.pack_size_milli)
    await shop(() => api.addShopping({ ingredient_id: lvl.ingredient_id, quantity_milli: milli!, note: adding.note }), `${lvl.name} added to the list.`)
  } else {
    if (adding.name.trim().length < 2) { error.value = 'Say what to buy.'; return }
    const milli = typedToMilli('each', String(adding.amount) || '1')
    if (milli === null) { error.value = 'Say how many.'; return }
    await shop(() => api.addShopping({ name: adding.name.trim(), quantity_milli: milli, unit_text: adding.unitText, note: adding.note }), `${adding.name.trim()} added to the list.`)
  }
  if (!error.value) adding.open = false
}
const addInPacks = ref(false)
async function changeAmount(row: ShoppingRow, step: number) {
  const unitStep = row.pack_size_milli > 1000 ? row.pack_size_milli : (row.unit === 'kg' || row.unit === 'l') ? 1000 : 1000
  const next = row.quantity_milli + step * unitStep
  if (next <= 0) return removeLine(row)
  await shop(() => api.changeShopping(row.id, { quantity_milli: next }))
}
async function typeAmount(row: ShoppingRow) {
  const unit = row.ingredient_id ? (row.unit === 'kg' || row.unit === 'l' ? row.unit : unitName(row.unit, 2)) : (row.unit_text || 'how many')
  const typed = window.prompt(`How much ${row.name} to buy (${unit})?`, String(row.quantity_milli / 1000))
  if (typed === null) return
  const milli = typedToMilli(row.unit, typed)
  if (milli === null) { error.value = 'That is not an amount.'; return }
  await shop(() => api.changeShopping(row.id, { quantity_milli: milli }))
}
const removeLine = (row: ShoppingRow) => shop(() => api.finishShopping(row.id, 'remove'), `${row.name} taken off the list.`)
const boughtLine = (row: ShoppingRow) => shop(() => api.finishShopping(row.id, 'bought'), `${row.name} ticked off. Add it to stock when it arrives (Buying in, or Adjust then Add).`)
function lineAmount(row: ShoppingRow) {
  if (!row.ingredient_id) {
    const n = row.quantity_milli / 1000
    return `${n.toLocaleString('en-ZM', { maximumFractionDigits: 2 })}${row.unit_text ? ' ' + row.unit_text : ''}`
  }
  return packAmount(row.unit, row.quantity_milli, row.pack_name, row.pack_size_milli)
}
/** The list as plain text, to send to whoever goes to the market. */
async function shareList() {
  const lines = list.value.items.map((r) => `- ${r.name}: ${lineAmount(r)}${r.note ? ' (' + r.note + ')' : ''}`)
  const text = `The Green Buffet shopping list\n${lines.join('\n')}\nAbout ${kwacha(list.value.estimate_ngwee)}`
  try {
    if (navigator.share) await navigator.share({ title: 'Shopping list', text })
    else { await navigator.clipboard.writeText(text); note.value = 'The list is copied. Paste it into WhatsApp or a message.' }
  } catch {
    /* the person closed the share sheet */
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    levels.value = await api.stockLevels()
    if (tab.value === 'moves') moves.value = await api.stockMoves()
    await loadShopping()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load stock.'
  } finally {
    loading.value = false
  }
}

async function pick(t: 'levels' | 'shopping' | 'moves') {
  tab.value = t
  if (t === 'moves' && !moves.value.length) {
    try {
      moves.value = await api.stockMoves()
    } catch (e) {
      error.value = e instanceof ApiError ? e.message : 'Could not load the movements.'
    }
  }
}

// ---- adjusting one ingredient, in a sheet rather than browser prompts ----
type Kind = 'count' | 'waste' | 'add' | 'reorder'
const editing = ref<StockLevel | null>(null)
const kind = ref<Kind>('count')
const typed = ref('')
const why = ref('')
const WASTE_REASONS = ['Expired', 'Spoiled', 'Burnt', 'Damaged packaging', 'Preparation mistake',
  'Customer return thrown away', 'Spilled', 'Equipment failure', 'Other']
const wasteReason = ref('Spoiled')
const busy = ref(false)

const kinds: { v: Kind; label: string; ask: string }[] = [
  { v: 'count', label: 'Count the shelf', ask: 'How much is actually on the shelf?' },
  { v: 'add', label: 'Add', ask: 'How much came in (not through Buying in)?' },
  { v: 'waste', label: 'Thrown away', ask: 'How much was thrown away?' },
  { v: 'reorder', label: 'Warn me at', ask: 'Warn me when stock falls to' },
]
const asking = computed(() => kinds.find((k) => k.v === kind.value)!)

function adjust(row: StockLevel) {
  editing.value = row
  kind.value = 'count'
  typed.value = fromMilli(row.unit, Math.max(row.quantity_milli, 0))
  why.value = ''
}

function setKind(k: Kind) {
  const row = editing.value
  kind.value = k
  if (!row) return
  typed.value = k === 'count' ? fromMilli(row.unit, Math.max(row.quantity_milli, 0))
    : k === 'reorder' ? fromMilli(row.unit, row.reorder_milli) : ''
}

async function save() {
  const row = editing.value
  if (!row) return
  const milli = toMilli(row.unit, typed.value)
  if (milli === null && !(kind.value === 'count' && String(typed.value).trim() === '0')) {
    error.value = 'That is not an amount.'
    return
  }
  const amount = milli ?? 0
  busy.value = true
  error.value = ''
  try {
    let saved: StockLevel
    if (kind.value === 'count') saved = await api.countStock(row.ingredient_id, amount)
    else if (kind.value === 'waste') saved = await api.adjustStock(row.ingredient_id, -amount, 'waste', (wasteReason.value + (why.value.trim() ? ': ' + why.value.trim() : '')).slice(0, 200))
    else if (kind.value === 'add') saved = await api.adjustStock(row.ingredient_id, amount, 'adjustment', why.value.trim() || 'Added by hand')
    else saved = await api.setReorderLevel(row.ingredient_id, amount)
    levels.value = levels.value.map((r) => (r.ingredient_id === saved.ingredient_id ? saved : r))
    note.value = `${row.name}: saved.`
    editing.value = null
    if (tab.value === 'moves') moves.value = await api.stockMoves()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save that.'
  } finally {
    busy.value = false
  }
}

function when(iso: string) {
  return new Date(iso).toLocaleString('en-GB', {
    day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka',
  })
}

function unitWord(unit: string) {
  const u = entryUnit(unit)
  return u === 'how many' ? unitName(unit, 2) : u
}

onMounted(load)
</script>

<template>
  <AppShell>
    <PageHead title="Inventory" lead="What is in the store room. Deliveries add to it, every sale takes from it through the recipes, and a count puts right whatever the shelves actually say." />

    <div class="tabrow">
      <div class="tabs" style="margin: 0">
        <button :class="{ on: tab === 'levels' }" @click="pick('levels')">Stock levels</button>
        <button :class="{ on: tab === 'shopping' }" @click="pick('shopping')">
          Shopping list <span v-if="list.items.length" class="badge">{{ list.items.length }}</span>
        </button>
        <button :class="{ on: tab === 'moves' }" @click="pick('moves')">Movements</button>
      </div>
      <SubNav v-if="session.can('purchases.manage')" :links="[{ to: '/purchases', label: 'Buying in' }]" />
      <span class="muted value">Stock value <b>{{ kwachaShort(value) }}</b></span>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="note" class="notice">{{ note }}</p>
    <p v-if="negative.length" class="warn-note">
      {{ negative.map((r) => r.name).join(', ') }}
      {{ negative.length === 1 ? 'has' : 'have' }} gone below nothing: more was sold than was ever counted in.
      Count {{ negative.length === 1 ? 'it' : 'them' }} and the figure corrects itself.
    </p>

    <p v-if="loading" class="muted">Loading…</p>

    <!-- stock levels -->
    <template v-else-if="tab === 'levels'">
      <div class="summary">
        <button class="sum" :class="{ on: showing === 'all' }" @click="showing = 'all'">
          <b>{{ levels.length }}</b><span>Items</span>
        </button>
        <button class="sum warn" :class="{ on: showing === 'low' }" @click="showing = 'low'">
          <b>{{ lowItems.length }}</b><span>Running low</span>
        </button>
        <button class="sum danger" :class="{ on: showing === 'out' }" @click="showing = 'out'">
          <b>{{ outItems.length }}</b><span>Out or to check</span>
        </button>
        <button class="sum ok" :class="{ on: showing === 'fine' }" @click="showing = 'fine'">
          <b>{{ levels.length - lowItems.length - outItems.length }}</b><span>Fine</span>
        </button>
      </div>
      <div class="filter">
        <input v-model="search" type="search" class="find" placeholder="Find an item: eggs, chicken, Coke" aria-label="Find an item" />
        <button v-if="lowItems.length + outItems.length && mayShop" class="btn-outline btn-small" @click="pick('shopping')">
          Plan the shopping
        </button>
      </div>
      <p class="muted small how">
        Tap <b>Update</b> to count the shelf, add stock that came in, record something thrown away, or set when to be warned.
        Weighed items are typed in grams, poured ones in millilitres, and counted ones (eggs, bottles) as a number.
      </p>
      <div v-if="categoryNames.length > 1" class="cat-chips" role="group" aria-label="Category">
        <button :class="{ on: !catPick }" @click="catPick = ''">All</button>
        <button v-for="[id, name] in categoryNames" :key="id || 'none'" :class="{ on: catPick === (id || 'none') }"
                @click="catPick = id || 'none'">{{ name }}</button>
      </div>
      <div v-if="!levels.length" class="empty">No inventory items added yet. Add them under Ingredients and stock items.</div>
      <div v-else-if="!groups.length" class="empty">Nothing matches.</div>
      <template v-else>
      <section v-for="g in groups" :key="g.id || 'none'" class="stock-group">
        <h3 class="group-head">{{ g.name }}
          <span class="muted small">{{ g.rows.length }} item{{ g.rows.length === 1 ? '' : 's' }}<template v-if="g.low"> · {{ g.low }} low</template><template v-if="g.out"> · {{ g.out }} out</template></span>
        </h3>
      <ul class="cards">
        <li v-for="row in g.rows" :key="row.ingredient_id" class="stock-card" :class="standing(row).tone">
          <div class="top">
            <div>
              <b class="name">{{ row.name }}</b>
              <span class="pill" :class="standing(row).tone">{{ standing(row).word }}</span>
            </div>
            <button v-if="mayAdjust" class="btn-outline btn-small" @click="adjust(row)">Update</button>
          </div>
          <div class="amounts">
            <span class="have"><b>{{ packAmount(row.unit, row.quantity_milli, row.pack_name, row.pack_size_milli) }}</b> on hand</span>
            <span v-if="row.reorder_milli" class="muted">Warn at {{ stockAmount(row.unit, row.reorder_milli) }}</span>
          </div>
          <div v-if="row.reorder_milli" class="level" :title="standing(row).hint">
            <span :class="standing(row).tone" :style="{ width: fill(row) }" />
            <i :style="{ left: marker(row) }" />
          </div>
          <p class="muted small">
            {{ kwacha(row.cost_ngwee) }} per {{ COUNTED.includes(row.unit) ? unitName(row.unit, 1) : row.unit }}
            · used in {{ row.used_in }} recipe{{ row.used_in === 1 ? '' : 's' }}
            <template v-if="standing(row).hint"> · {{ standing(row).hint }}</template>
          </p>
        </li>
      </ul>
      </section>
      </template>
    </template>

    <!-- the shopping list -->
    <template v-else-if="tab === 'shopping'">
      <section v-if="list.suggestions.length" class="panel suggest">
        <div class="head">
          <b>Running low, not on the list yet</b>
          <button v-if="mayShop" class="btn-outline btn-small" :disabled="shopBusy" @click="shop(api.addSuggested, 'Everything running low is on the list.')">
            Add all {{ list.suggestions.length }}
          </button>
        </div>
        <ul class="plain">
          <li v-for="g in list.suggestions" :key="g.ingredient_id">
            <span><b>{{ g.name }}</b> <span class="muted">· {{ stockAmount(g.unit, g.on_hand_milli) }} left · suggest {{ packAmount(g.unit, g.suggest_milli, g.pack_name, g.pack_size_milli) }}</span></span>
            <button v-if="mayShop" class="btn-quiet btn-small" :disabled="shopBusy"
                    @click="shop(() => api.addShopping({ ingredient_id: g.ingredient_id, quantity_milli: g.suggest_milli }), `${g.name} added.`)">Add</button>
          </li>
        </ul>
      </section>

      <div class="list-head">
        <h2>To buy</h2>
        <div class="row">
          <button v-if="mayShop" class="btn-primary btn-small" @click="startAdding()">Add an item</button>
          <button v-if="list.items.length" class="btn-outline btn-small" @click="shareList">Share the list</button>
        </div>
      </div>
      <div v-if="!list.items.length" class="empty">The list is empty. Add what you need, or add the items running low.</div>
      <ul v-else class="cards">
        <li v-for="r in list.items" :key="r.id" class="stock-card">
          <div class="top">
            <div>
              <b class="name">{{ r.name }}</b>
              <span v-if="!r.ingredient_id" class="pill neutral">Not a stock item</span>
            </div>
            <span v-if="r.estimate_ngwee !== null" class="muted">about <b>{{ kwacha(r.estimate_ngwee) }}</b></span>
          </div>
          <div class="amounts">
            <div class="stepper">
              <button v-if="mayShop" class="btn-quiet btn-small step" :disabled="shopBusy" :aria-label="`Less ${r.name}`" @click="changeAmount(r, -1)">−</button>
              <button class="qty" :disabled="!mayShop || shopBusy" @click="typeAmount(r)">{{ lineAmount(r) }}</button>
              <button v-if="mayShop" class="btn-quiet btn-small step" :disabled="shopBusy" :aria-label="`More ${r.name}`" @click="changeAmount(r, 1)">+</button>
            </div>
            <span v-if="r.on_hand_milli !== null" class="muted">{{ stockAmount(r.unit, r.on_hand_milli) }} on hand</span>
          </div>
          <p v-if="r.note" class="muted small">{{ r.note }}</p>
          <div v-if="mayShop" class="row end">
            <button class="btn-quiet btn-small" :disabled="shopBusy" @click="removeLine(r)">Remove</button>
            <button class="btn-outline btn-small" :disabled="shopBusy" @click="boughtLine(r)">Bought</button>
          </div>
        </li>
      </ul>
      <p v-if="list.items.length" class="total-line">Estimated total <b>{{ kwacha(list.estimate_ngwee) }}</b></p>
      <RouterLink v-if="list.items.length && session.can('purchases.manage')" to="/purchases" class="btn-outline" style="margin-top: .6rem">
        Make a purchase order from a supplier
      </RouterLink>

      <!-- adding to the list -->
      <div v-if="adding.open" class="sheet-back" @click.self="adding.open = false">
        <section class="sheet">
          <div class="sheet-head">
            <h2>Add to the shopping list</h2>
            <button class="btn-quiet btn-small" @click="adding.open = false">Close</button>
          </div>
          <label class="field">
            What
            <select v-model="adding.pick">
              <option value="">Something else (type it below)</option>
              <option v-for="r in levels" :key="r.ingredient_id" :value="r.ingredient_id">{{ r.name }}</option>
            </select>
          </label>
          <label v-if="!adding.pick" class="field" style="margin-top: .7rem">
            Name
            <input v-model="adding.name" type="text" maxlength="80" placeholder="Washing-up liquid" />
          </label>
          <div class="row" style="margin-top: .7rem">
            <label class="field grow">
              How much
              <span v-if="pickedLevel" class="muted small">
                ({{ addInPacks && pickedLevel.pack_name ? pickedLevel.pack_name + 's' : pickedLevel.unit === 'kg' || pickedLevel.unit === 'l' ? pickedLevel.unit : unitName(pickedLevel.unit, 2) }})
              </span>
              <input v-model="adding.amount" type="number" min="0" step="any" placeholder="2" />
            </label>
            <label v-if="!adding.pick" class="field grow">
              Counted in
              <input v-model="adding.unitText" type="text" maxlength="20" placeholder="bottles, packets" />
            </label>
          </div>
          <label v-if="pickedLevel && pickedLevel.pack_name && pickedLevel.pack_size_milli > 1000" class="switch" style="margin-top: .6rem">
            <input v-model="addInPacks" type="checkbox" />
            Count in {{ pickedLevel.pack_name }}s of {{ pickedLevel.pack_size_milli / 1000 }}
          </label>
          <label class="field" style="margin-top: .7rem">
            Note (optional)
            <input v-model="adding.note" type="text" maxlength="200" placeholder="Large ones, from Shoprite" />
          </label>
          <div class="row end" style="margin-top: 1rem">
            <button class="btn-quiet" @click="adding.open = false">Cancel</button>
            <button class="btn-primary" :disabled="shopBusy" @click="saveAdding">Add to the list</button>
          </div>
        </section>
      </div>
    </template>

    <!-- movements -->
    <template v-else>
      <p class="muted">Every change, newest first. Nothing here is ever edited.</p>
      <div v-if="!moves.length" class="empty">No movements yet.</div>
      <div v-else class="table-wrap">
        <table>
          <thead>
            <tr><th>When</th><th>Item</th><th>What</th><th class="num">Amount</th><th class="num hide-small">Left</th><th class="hide-small">Reference</th></tr>
          </thead>
          <tbody>
            <tr v-for="m in moves" :key="m.id">
              <td class="muted tnum">{{ when(m.at) }}</td>
              <td>{{ m.ingredient_name }}</td>
              <td><span class="pill" :class="{ neutral: m.quantity_milli < 0 }">{{ m.kind_label }}</span></td>
              <td class="num" :class="m.quantity_milli < 0 ? 'out' : 'in'">
                {{ m.quantity_milli > 0 ? '+' : '' }}{{ stockAmount(m.unit, m.quantity_milli) }}
              </td>
              <td class="num hide-small muted">{{ stockAmount(m.unit, m.balance_milli) }}</td>
              <td class="hide-small muted">{{ m.reference || m.note }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- adjust -->
    <div v-if="editing" class="sheet-back" @click.self="editing = null">
      <section class="sheet">
        <div class="sheet-head">
          <div>
            <h2>{{ editing.name }}</h2>
            <p class="muted">{{ stockAmount(editing.unit, editing.quantity_milli) }} on hand</p>
          </div>
          <button class="btn-quiet btn-small" @click="editing = null">Close</button>
        </div>
        <div class="tabs">
          <button v-for="k in kinds" :key="k.v" :class="{ on: kind === k.v }" @click="setKind(k.v)">{{ k.label }}</button>
        </div>
        <label class="field">
          {{ asking.ask }} ({{ unitWord(editing.unit) }})
          <input v-model="typed" type="number" min="0" step="any" />
        </label>
        <label v-if="kind === 'waste'" class="field" style="margin-top: .8rem">
          Reason
          <select v-model="wasteReason">
            <option v-for="r in WASTE_REASONS" :key="r" :value="r">{{ r }}</option>
          </select>
        </label>
        <p v-if="kind === 'waste' && editing && Number(typed) > 0" class="muted small">
          Estimated cost: <b>{{ kwacha(Math.round((toMilli(editing.unit, typed) ?? 0) * editing.cost_ngwee / 1000)) }}</b>
          (booked as a loss automatically). If food is unsafe, set it aside now; nobody needs to approve that first.
        </p>
        <label v-if="kind === 'waste' || kind === 'add'" class="field" style="margin-top: .8rem">
          {{ kind === 'waste' ? 'Notes (optional)' : 'Why' }}
          <input v-model="why" type="text" maxlength="200" :placeholder="kind === 'waste' ? 'Went off in the fridge' : 'Borrowed from next door'" />
        </label>
        <div class="row end" style="margin-top: 1rem">
          <button class="btn-quiet" @click="editing = null">Cancel</button>
          <button class="btn-primary" :disabled="busy" @click="save">Save</button>
        </div>
      </section>
    </div>
  </AppShell>
</template>

<style scoped>
.tabrow { display: flex; align-items: center; gap: .8rem; flex-wrap: wrap; margin-bottom: 1rem; }
.tabrow :deep(.subnav) { margin: 0; }
.value { margin-left: auto; }
.badge { display: inline-grid; place-items: center; min-width: 20px; height: 20px; padding: 0 .35rem; border-radius: 999px; background: var(--danger); color: #fff; font-size: .72rem; margin-left: .25rem; }
.filter { display: flex; align-items: center; gap: .8rem; margin-bottom: .8rem; flex-wrap: wrap; }
.small { font-size: .82rem; margin: .1rem 0 0; }
.lowname { color: var(--danger); }
.level-col { width: 30%; }
.level { position: relative; height: 8px; border-radius: 999px; background: var(--leaf-soft); }
.level span { display: block; height: 100%; border-radius: inherit; background: var(--green); }
.level span.red { background: var(--danger); }
.level i { position: absolute; top: -4px; bottom: -4px; width: 2px; background: var(--ink); opacity: .55; }
.act { text-align: right; }
.in { color: var(--green-deep); }
.out { color: var(--kraft-ink); }
tr.total td { font-family: var(--display); font-weight: 900; border-top: 2px solid var(--ink); }
.summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: .6rem; margin-bottom: .8rem; }
.sum { display: grid; gap: .1rem; text-align: left; padding: .7rem .9rem; border-radius: 14px; border: 1.5px solid var(--line);
  background: var(--panel); color: var(--ink); cursor: pointer; min-height: 64px; }
.sum b { font-size: 1.4rem; font-family: var(--display); }
.sum span { font-size: .85rem; color: var(--muted); }
.sum.on { border-color: var(--green); box-shadow: 0 0 0 2px var(--green) inset; }
.sum.warn b { color: var(--warn); }
.sum.danger b { color: var(--danger); }
.sum.ok b { color: var(--green-mid); }
.find { flex: 1 1 16rem; min-height: 44px; }
.how { margin: 0 0 .8rem; }
.cards { list-style: none; margin: 0; padding: 0; display: grid; gap: .6rem; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); }
.stock-card { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: .8rem .9rem; display: grid; gap: .45rem; }
.stock-card.danger { border-left: 4px solid var(--danger); }
.stock-card.warn { border-left: 4px solid var(--warn); }
.stock-card .top { display: flex; justify-content: space-between; align-items: flex-start; gap: .6rem; }
.stock-card .name { display: block; font-size: 1rem; margin-bottom: .2rem; }
.stock-card .amounts { display: flex; justify-content: space-between; align-items: center; gap: .6rem; flex-wrap: wrap; }
.have b { font-size: 1.05rem; }
.level span.warn { background: var(--warn); }
.level span.danger { background: var(--danger); }
.pill.warn { background: var(--warn-soft); color: var(--warn); }
.pill.danger { background: var(--danger-soft, var(--warn-soft)); color: var(--danger); }
.pill.ok { background: var(--leaf-soft); color: var(--green-deep); }
.suggest { margin-bottom: 1rem; }
.suggest .head, .list-head { display: flex; justify-content: space-between; align-items: center; gap: .6rem; flex-wrap: wrap; margin-bottom: .6rem; }
.list-head h2 { margin: 0; }
.plain { list-style: none; margin: 0; padding: 0; display: grid; gap: .4rem; }
.plain li { display: flex; justify-content: space-between; align-items: center; gap: .6rem; padding: .35rem 0; border-bottom: 1px solid var(--line); }
.stepper { display: flex; align-items: center; gap: .3rem; }
.stepper .step { width: 40px; min-height: 40px; justify-content: center; font-size: 1.2rem; }
.qty { min-height: 40px; padding: .3rem .8rem; border-radius: 10px; border: 1.5px solid var(--line); background: var(--paper); color: var(--ink); font-weight: 700; cursor: pointer; }
.total-line { margin: .8rem 0 0; font-size: 1.05rem; text-align: right; }
.total-line b { font-family: var(--display); font-size: 1.3rem; }
.grow { flex: 1 1 8rem; }
.cat-chips { display: flex; flex-wrap: wrap; gap: .4rem; margin: .4rem 0 .8rem; }
.cat-chips button { border: 1px solid var(--line, #d9dfd6); background: var(--paper, #fff); border-radius: 999px; padding: .35rem .8rem; font: inherit; font-size: .88rem; cursor: pointer; min-height: 36px; }
.cat-chips button.on { background: var(--green, #2f6b3a); color: #fff; border-color: transparent; }
.stock-group { margin-bottom: 1.2rem; }
.group-head { display: flex; align-items: baseline; gap: .6rem; margin: .8rem 0 .5rem; font-size: 1.02rem; }
</style>
