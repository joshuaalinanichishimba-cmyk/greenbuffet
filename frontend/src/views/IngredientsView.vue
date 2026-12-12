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

const form = reactive({ name: '', unit: 'kg', cost: '', note: '', packName: '', packSize: '', saving: false })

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
onMounted(load)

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
    })
    Object.assign(form, { name: '', unit: form.unit, cost: '', note: '', packName: '', packSize: '', saving: false })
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
          Note
          <input v-model="form.note" type="text" placeholder="From Shoprite, 2 kg packs" />
        </label>
        <button class="btn-primary" :disabled="form.saving" @click="add">
          {{ form.saving ? 'Adding…' : 'Add' }}
        </button>
      </div>
    </section>

    <div class="toolbar">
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
            <th>Measured in</th>
            <th>Cost</th>
            <th>Used in</th>
            <th v-if="mayEdit"></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="i in ingredients" :key="i.id" :class="{ retired: !i.is_active }">
            <td>
              <b>{{ i.name }}</b>
              <small v-if="i.note" class="muted">{{ i.note }}</small>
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
.toolbar { margin-bottom: 0.7rem; }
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
