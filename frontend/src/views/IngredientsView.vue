<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import AppShell from '../components/AppShell.vue'
import MenuTabs from '../components/MenuTabs.vue'
import { ApiError, api, type MenuIngredient } from '../services/api'
import { kwacha, toNgwee } from '../services/money'
import { COUNTED, UNIT_CHOICES, unitName } from '../services/quantities'
import { session } from '../stores/session'

const ingredients = ref<MenuIngredient[]>([])
const loading = ref(true)
const error = ref('')
const showRetired = ref(false)

const mayEdit = computed(() => session.can('menu.edit'))

const form = reactive({ name: '', unit: 'kg', cost: '', note: '', packName: '', packSize: '', category: '', saving: false })

// ---- store-room categories ("lines"): Drinks, Meat, Packaging… ----
interface InvCategory { id: string; name: string; sort: number; is_active: boolean; items: number }
const cats = ref<InvCategory[]>([])
const mayCats = computed(() => session.can('menu.edit') || session.can('inventory.adjust'))
const catForm = reactive({ name: '', busy: false })
const activeCats = computed(() => cats.value.filter((c) => c.is_active))
async function loadCats() {
  try { cats.value = await api.get<InvCategory[]>('/menu/inventory-categories?include_archived=true') } catch { /* shown elsewhere */ }
}
async function catCall(run: () => Promise<unknown>, done = '') {
  error.value = ''
  catForm.busy = true
  try { await run(); await loadCats(); if (done) notice.value = done } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not change the categories.'
  } finally { catForm.busy = false }
}
const addCat = () => catCall(async () => { await api.post('/menu/inventory-categories', { name: catForm.name.trim() }); catForm.name = '' }, 'Category added.')
const addSuggested = () => catCall(() => api.post('/menu/inventory-categories/suggested', {}), 'The usual restaurant categories were added. Rename or archive any you do not need.')
function renameCat(c: InvCategory) {
  const name = window.prompt('New name for this category', c.name)
  if (name && name.trim() !== c.name) catCall(() => api.patch(`/menu/inventory-categories/${c.id}`, { name: name.trim() }), 'Renamed.')
}
const toggleCat = (c: InvCategory) => catCall(() => api.post(`/menu/inventory-categories/${c.id}/active`, { active: !c.is_active }), c.is_active ? 'Archived.' : 'Restored.')
function deleteCat(c: InvCategory) {
  if (window.confirm(`Delete the category ${c.name}? Only an empty category can be deleted.`)) catCall(() => api.del(`/menu/inventory-categories/${c.id}`), 'Deleted.')
}
const notice = ref('')
const catName = (id?: string | null) => cats.value.find((c) => c.id === id)?.name ?? ''
const filterCat = ref('')
const listed = computed(() => ingredients.value.filter((i) => !filterCat.value
  || (filterCat.value === 'none' ? !i.category_id : i.category_id === filterCat.value)))

const units = UNIT_CHOICES
const groups = ['Weighed', 'Poured', 'Counted']
/** "per kg", "per bottle", "per piece". */
const per = (unit: string) => `per ${COUNTED.includes(unit) ? unitName(unit, 1) : unit}`
const packText = (i: MenuIngredient) =>
  i.pack_name && i.pack_size_milli > 1000 ? `Comes in a ${i.pack_name} of ${i.pack_size_milli / 1000} ${unitName(i.unit, 2)}` : ''

async function load() {
  loading.value = true
  error.value = ''
  try {
    ingredients.value = await api.ingredients(showRetired.value)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not load the ingredients.'
  } finally {
    loading.value = false
  }
}
onMounted(() => { load(); loadCats() })

async function add() {
  const cost = toNgwee(form.cost || '0')
  if (form.name.trim().length < 2) {
    error.value = 'Give the ingredient a name.'
    return
  }
  if (cost === null) {
    error.value = 'Enter the cost as a number, for example 85 or 85.50.'
    return
  }
  const packSize = form.packName.trim() ? Number(form.packSize) : 0
  if (form.packName.trim() && !(Number.isFinite(packSize) && packSize > 1)) {
    error.value = 'Say how many are in one pack, for example 24 bottles in a crate.'
    return
  }
  form.saving = true
  error.value = ''
  try {
    await api.createIngredient({
      name: form.name.trim(), unit: form.unit, cost_ngwee: cost, note: form.note.trim(),
      pack_name: form.packName.trim(), pack_size_milli: Math.round(packSize * 1000),
      category_id: form.category || null,
    })
    Object.assign(form, { name: '', unit: form.unit, cost: '', note: '', packName: '', packSize: '', category: form.category, saving: false })
    loadCats()
    await load()
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not add the ingredient.'
    form.saving = false
  }
}

async function recost(ingredient: MenuIngredient) {
  const typed = window.prompt(
    `What does it cost now, ${per(ingredient.unit)}?`,
    (ingredient.cost_ngwee / 100).toFixed(2),
  )
  if (typed === null) return
  const cost = toNgwee(typed)
  if (cost === null) {
    error.value = 'That is not a price. Use a number like 85 or 85.50.'
    return
  }
  await patch(ingredient, { cost_ngwee: cost })
}

async function repack(ingredient: MenuIngredient) {
  const name = window.prompt(
    'How does it come from the supplier? Type crate, tray, carton or case. Leave empty if it is bought loose.',
    ingredient.pack_name,
  )
  if (name === null) return
  if (!name.trim()) return patch(ingredient, { pack_name: '', pack_size_milli: 0 })
  const size = window.prompt(`How many ${unitName(ingredient.unit, 2)} are in one ${name.trim()}?`,
    ingredient.pack_size_milli ? String(ingredient.pack_size_milli / 1000) : '')
  if (size === null) return
  const n = Number(size)
  if (!Number.isFinite(n) || n <= 1) {
    error.value = 'A pack holds more than one.'
    return
  }
  await patch(ingredient, { pack_name: name.trim(), pack_size_milli: Math.round(n * 1000) })
}

// Only an ingredient never bought, counted or in a recipe can be deleted;
// otherwise the server explains and it can be retired instead.
async function removeIngredient(ingredient: MenuIngredient) {
  if (!window.confirm(`Delete ${ingredient.name}? Only an ingredient never bought, counted, used or in a recipe can be deleted. This cannot be undone.`)) return
  error.value = ''
  try {
    await api.del(`/menu/ingredients/${ingredient.id}`)
    ingredients.value = ingredients.value.filter((i) => i.id !== ingredient.id)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not delete it.'
  }
}

async function patch(ingredient: MenuIngredient, changes: Record<string, unknown>) {
  error.value = ''
  try {
    const saved = await api.patchIngredient(ingredient.id, changes)
    ingredients.value = ingredients.value.map((i) => (i.id === saved.id ? saved : i))
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Could not save that change.'
    await load()
  }
}
</script>

<template>
  <AppShell>
    <h1>Menu</h1>
    <p class="lead">
      What the kitchen buys, and what it costs. Recipes are written against this list, so a new
      supplier price here changes the cost of every dish that uses it.
    </p>
    <MenuTabs />

    <p v-if="error" class="error">{{ error }}</p>

    <section v-if="mayEdit" class="panel add">
      <b>Add an ingredient</b>
      <div class="add-grid">
        <label class="field">
          Name
          <input v-model="form.name" type="text" placeholder="Chicken breast" />
        </label>
        <label class="field">
          Measured in
          <select v-model="form.unit">
            <optgroup v-for="g in groups" :key="g" :label="g">
              <option v-for="u in units.filter((x) => x.group === g)" :key="u.value" :value="u.value">{{ u.label }}</option>
            </optgroup>
          </select>
        </label>
        <label class="field">
          Cost {{ per(form.unit) }}
          <input v-model="form.cost" type="text" inputmode="decimal" placeholder="85.00" />
        </label>
        <label v-if="COUNTED.includes(form.unit)" class="field">
          Comes in a (optional)
          <input v-model="form.packName" type="text" maxlength="20" placeholder="crate, tray, carton" />
        </label>
        <label v-if="COUNTED.includes(form.unit) && form.packName.trim()" class="field">
          {{ unitName(form.unit, 2) }} in one {{ form.packName.trim() }}
          <input v-model="form.packSize" type="number" min="2" step="1" placeholder="24" />
        </label>
        <label class="field">
          Category
          <select v-model="form.category">
            <option value="">Not grouped yet</option>
            <option v-for="c in activeCats" :key="c.id" :value="c.id">{{ c.name }}</option>
          </select>
        </label>
        <label class="field">
          Note
          <input v-model="form.note" type="text" placeholder="From Shoprite, 2 kg packs" />
        </label>
        <button class="btn-primary" :disabled="form.saving" @click="add">
          {{ form.saving ? 'Adding…' : 'Add' }}
        </button>
      </div>
    </section>

    <details v-if="mayCats" class="panel cats" :open="!cats.length">
      <summary><b>Store-room categories</b> <span class="muted small">{{ activeCats.length }} in use. Group stock into lines such as Drinks, Meat, Packaging.</span></summary>
      <p v-if="notice" class="notice">{{ notice }}</p>
      <div class="cat-add">
        <input v-model="catForm.name" type="text" maxlength="60" placeholder="New category, e.g. Drinks" @keyup.enter="catForm.name.trim().length > 1 && addCat()" />
        <button class="btn-outline btn-small" :disabled="catForm.busy || catForm.name.trim().length < 2" @click="addCat">Add category</button>
        <button class="btn-quiet btn-small" :disabled="catForm.busy" @click="addSuggested">Add the usual restaurant categories</button>
      </div>
      <p v-if="!cats.length" class="muted small">No categories yet. Nothing is filled in for you: add your own, or tap "Add the usual restaurant categories" for headings only (no items, no stock).</p>
      <ul v-else class="cat-list">
        <li v-for="c in cats" :key="c.id" :class="{ retired: !c.is_active }">
          <span><b>{{ c.name }}</b> <small class="muted">{{ c.items }} item{{ c.items === 1 ? '' : 's' }}<template v-if="!c.is_active"> · archived</template></small></span>
          <span class="actions">
            <button class="btn-quiet btn-small" @click="renameCat(c)">Rename</button>
            <button class="btn-quiet btn-small" @click="toggleCat(c)">{{ c.is_active ? 'Archive' : 'Restore' }}</button>
            <button v-if="!c.items" class="btn-quiet btn-small danger" @click="deleteCat(c)">Delete</button>
          </span>
        </li>
      </ul>
    </details>

    <div class="toolbar">
      <select v-if="cats.length" v-model="filterCat" class="cat-filter" aria-label="Show category">
        <option value="">All categories</option>
        <option v-for="c in cats" :key="c.id" :value="c.id">{{ c.name }}</option>
        <option value="none">Not grouped yet</option>
      </select>
      <label class="check">
        <input v-model="showRetired" type="checkbox" @change="load" />
        Show retired
      </label>
    </div>

    <p v-if="loading" class="muted">Loading…</p>
    <p v-else-if="!ingredients.length" class="muted">No ingredients yet.</p>

    <div v-else class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Ingredient</th>
            <th>Category</th>
            <th>Measured in</th>
            <th>Cost</th>
            <th>Used in</th>
            <th v-if="mayEdit"></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="i in listed" :key="i.id" :class="{ retired: !i.is_active }">
            <td>
              <b>{{ i.name }}</b>
              <small v-if="i.note" class="muted">{{ i.note }}</small>
            </td>
            <td>
              <select v-if="mayEdit" class="cat-pick" :value="i.category_id || ''" :aria-label="`Category for ${i.name}`"
                      @change="patch(i, { category_id: ($event.target as HTMLSelectElement).value })">
                <option value="">Not grouped yet</option>
                <option v-for="c in cats.filter((x) => x.is_active || x.id === i.category_id)" :key="c.id" :value="c.id">{{ c.name }}</option>
              </select>
              <span v-else>{{ catName(i.category_id) || 'Not grouped yet' }}</span>
            </td>
            <td>
              {{ units.find((u) => u.value === i.unit)?.label.replace(/ \(.*\)$/, '') ?? i.unit }}
              <small v-if="packText(i)" class="muted">{{ packText(i) }}</small>
            </td>
            <td class="num">{{ kwacha(i.cost_ngwee) }} <small class="muted">{{ per(i.unit) }}</small></td>
            <td class="num">{{ i.used_in }} recipe{{ i.used_in === 1 ? '' : 's' }}</td>
            <td v-if="mayEdit" class="actions">
              <button class="btn-quiet btn-small" @click="recost(i)">New cost</button>
              <button v-if="COUNTED.includes(i.unit)" class="btn-quiet btn-small" @click="repack(i)">Pack size</button>
              <button class="btn-quiet btn-small" @click="patch(i, { is_active: !i.is_active })">
                {{ i.is_active ? 'Retire' : 'Bring back' }}
              </button>
              <button v-if="!i.is_active" class="btn-quiet btn-small danger" @click="removeIngredient(i)">Delete</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </AppShell>
</template>

<style scoped>
.add { margin-bottom: 0.8rem; }
.add > b { display: block; margin-bottom: 0.7rem; }
.add-grid { display: grid; gap: 0.7rem; grid-template-columns: 1fr; align-items: end; }
.toolbar { margin-bottom: 0.7rem; display: flex; gap: .8rem; align-items: center; flex-wrap: wrap; }
.cats { margin-bottom: .8rem; }
.cats summary { cursor: pointer; display: flex; gap: .5rem; align-items: baseline; flex-wrap: wrap; }
.cat-add { display: flex; gap: .5rem; flex-wrap: wrap; margin: .7rem 0; }
.cat-add input { flex: 1 1 220px; }
.cat-list { list-style: none; padding: 0; margin: 0; }
.cat-list li { display: flex; justify-content: space-between; gap: .5rem; align-items: center; padding: .4rem 0; border-top: 1px solid var(--line); flex-wrap: wrap; }
.cat-list li.retired { opacity: .6; }
.cat-pick { min-width: 150px; }
.check { display: flex; gap: 0.4rem; align-items: center; font-size: 0.88rem; }
.check input { width: 17px; height: 17px; accent-color: var(--green-mid); }
.num { white-space: nowrap; }
td small { display: block; font-size: 0.76rem; }
tr.retired { opacity: 0.6; }
.actions { display: flex; gap: 0.35rem; flex-wrap: wrap; }

@media (min-width: 820px) {
  .add-grid { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
}
</style>
