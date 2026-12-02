<!--
  "Report a problem": open to everyone, from the account menu.

  The person describes what went wrong and may add up to three pictures
  (a screenshot, or a photo of the screen or printer from a phone). The page they were on, the
  version and the reference of the last error the server gave are added for
  them; the device is read by the server. The report goes to IT, and the
  reply appears on the person's profile under Problem reports.
-->
<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { useRoute } from 'vue-router'
import { APP_VERSION, ApiError, api, getToken, lastError } from '../services/api'

const emit = defineEmits<{ close: [] }>()
const route = useRoute()
const description = ref('')
const module = ref('')
const priority = ref('normal')
const busy = ref(false)
const error = ref('')
const sent = ref('')
const recent = Date.now() - lastError.at < 30 * 60_000
const pictures = ref<{ file: File; url: string }[]>([])
const pictureNote = ref('')

function addPictures(event: Event) {
  const input = event.target as HTMLInputElement
  pictureNote.value = ''
  for (const file of Array.from(input.files ?? [])) {
    if (pictures.value.length >= 3) { pictureNote.value = 'Up to three pictures.'; break }
    if (!/^image\/(png|jpeg|webp)$/.test(file.type)) { pictureNote.value = 'Pictures only: PNG, JPEG or WebP.'; continue }
    if (file.size > 6 * 1024 * 1024) { pictureNote.value = `${file.name} is over 6 MB.`; continue }
    pictures.value.push({ file, url: URL.createObjectURL(file) })
  }
  input.value = ''
}
function dropPicture(i: number) {
  URL.revokeObjectURL(pictures.value[i].url)
  pictures.value.splice(i, 1)
}
onBeforeUnmount(() => pictures.value.forEach((p) => URL.revokeObjectURL(p.url)))

/** Sends one picture to the report; the server keeps only the image itself. */
async function upload(ticketId: string, file: File) {
  const form = new FormData()
  form.append('file', file)
  const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
  const r = await fetch(`${base}/tickets/${ticketId}/screenshots`, {
    method: 'POST', body: form, headers: { Authorization: `Bearer ${getToken()}` },
  })
  if (!r.ok) {
    let detail = 'A picture could not be added.'
    try { detail = (await r.json()).detail ?? detail } catch { /* not JSON */ }
    throw new Error(detail)
  }
}
const pictureProblem = ref('')

const MODULES = [['', 'Not sure'], ['till', 'Till'], ['kitchen', 'Kitchen display'], ['orders', 'Orders'],
  ['payments', 'Payments'], ['stock', 'Stock'], ['books', 'Books'], ['payroll', 'Payroll'], ['printer', 'Printer'],
  ['network', 'Internet or network'], ['sign-in', 'Signing in'], ['other', 'Something else']]

async function send() {
  busy.value = true
  error.value = ''
  try {
    const t = await api.post<{ id: string; number: string }>('/tickets', {
      description: description.value, module: module.value, priority: priority.value,
      page: route.fullPath, app_version: APP_VERSION, error_reference: recent ? lastError.reference : '',
    })
    sent.value = t.number
    // The report is in; a picture that fails is said, not a reason to resend.
    for (const p of pictures.value) {
      try {
        await upload(t.id, p.file)
      } catch (e) {
        pictureProblem.value = e instanceof Error ? e.message : 'A picture could not be added.'
      }
    }
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'The report could not be sent. Tell a manager instead.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="scrim" role="dialog" aria-modal="true" aria-label="Report a problem" @click.self="emit('close')">
    <form v-if="!sent" class="card box" @submit.prevent="send">
      <h2>Report a problem</h2>
      <p class="muted small">Say what you were doing and what went wrong. The page, the version
        <template v-if="recent && lastError.reference">and error reference {{ lastError.reference }}</template> are added for you.</p>
      <label class="field">What happened
        <textarea v-model="description" class="input" rows="4" minlength="5" required
                  placeholder="e.g. I pressed Take payment and nothing happened. The customer paid by MTN." />
      </label>
      <div class="row">
        <label class="field">Which part
          <select v-model="module" class="input"><option v-for="[v, l] in MODULES" :key="v" :value="v">{{ l }}</option></select>
        </label>
        <label class="field">How urgent
          <select v-model="priority" class="input">
            <option value="low">Can wait</option><option value="normal">Normal</option>
            <option value="high">Slowing us down</option><option value="urgent">We cannot sell</option>
          </select>
        </label>
      </div>
      <div class="pics">
        <span class="field-label">Pictures (optional, up to 3)</span>
        <div class="pic-row">
          <figure v-for="(p, i) in pictures" :key="p.url">
            <img :src="p.url" alt="Picture to send" />
            <button type="button" class="x" :aria-label="`Remove picture ${i + 1}`" @click="dropPicture(i)">×</button>
          </figure>
          <label v-if="pictures.length < 3" class="add">
            <span>+ Add a screenshot or photo</span>
            <input type="file" accept="image/png,image/jpeg,image/webp" multiple @change="addPictures" />
          </label>
        </div>
        <p v-if="pictureNote" class="muted small">{{ pictureNote }}</p>
        <p class="muted small">On a computer press PrtScn (Windows) and save it, or take a photo with a phone.</p>
      </div>
      <p v-if="error" class="error">{{ error }}</p>
      <div class="row end">
        <button type="button" class="btn-ghost btn-sm" @click="emit('close')">Cancel</button>
        <button class="btn-primary btn-sm" :disabled="busy || description.trim().length < 5">{{ busy ? 'Sending…' : 'Send to IT' }}</button>
      </div>
    </form>
    <div v-else class="card box">
      <h2>Sent: {{ sent }}</h2>
      <p>IT has it. You will see their reply and its progress on your profile, under Problem reports.</p>
      <p v-if="pictureProblem" class="error">{{ pictureProblem }} The report itself was sent.</p>
      <p class="muted small">If you cannot sell at all, tell the manager on duty now as well.</p>
      <div class="row end"><button class="btn-primary btn-sm" @click="emit('close')">Done</button></div>
    </div>
  </div>
</template>

<style scoped>
.scrim { position: fixed; inset: 0; z-index: 150; display: grid; place-items: center; padding: 16px; background: #0007; }
.box { width: min(520px, 100%); display: grid; gap: .75rem; }
.field { display: grid; gap: .25rem; font-weight: 600; font-size: .9rem; flex: 1 1 12rem; }
.row { display: flex; gap: .6rem; flex-wrap: wrap; align-items: flex-end; }
.row.end { justify-content: flex-end; }
.error { color: var(--danger); font-weight: 600; }
.pics { display: grid; gap: .35rem; }
.field-label { font-weight: 600; font-size: .9rem; }
.pic-row { display: flex; gap: .5rem; flex-wrap: wrap; }
.pic-row figure { position: relative; margin: 0; }
.pic-row img { width: 88px; height: 66px; object-fit: cover; border-radius: 8px; border: 1px solid var(--line); display: block; }
.x { position: absolute; top: -8px; right: -8px; width: 26px; height: 26px; border-radius: 50%; border: 0;
  background: var(--danger); color: #fff; font-size: 1rem; line-height: 1; cursor: pointer; }
.add { display: grid; place-items: center; min-width: 150px; height: 66px; padding: 0 .7rem; border: 1.5px dashed var(--line);
  border-radius: 8px; cursor: pointer; font-weight: 600; font-size: .85rem; color: var(--green-deep); }
.add input { display: none; }
.small { font-size: .82rem; margin: 0; }
</style>
