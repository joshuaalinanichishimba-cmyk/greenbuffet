/**
 * "You have unsaved changes": asks before a form with typed-in changes is
 * left, by the Back button, a menu link, the browser's back, a reload or
 * closing the tab. Never asks when nothing was changed.
 *
 *   const { dirty, markClean } = useUnsavedChanges(() => ({ ...form }))
 *   // after loading and after saving: markClean()
 *
 * The state function returns plain data; it is compared as JSON, so the
 * check costs nothing worth measuring for a form.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'

export const LEAVE_MESSAGE = 'You have changes that are not saved. Leave without saving them?'

export function confirmLeave(message = LEAVE_MESSAGE): boolean {
  return window.confirm(message)
}

export function useUnsavedChanges(state: () => unknown, message = LEAVE_MESSAGE) {
  const snap = () => {
    try {
      return JSON.stringify(state())
    } catch {
      return ''
    }
  }
  const saved = ref(snap())
  const dirty = computed(() => snap() !== saved.value)
  function markClean() {
    saved.value = snap()
  }

  onBeforeRouteLeave(() => (dirty.value ? confirmLeave(message) : true))

  function onUnload(e: BeforeUnloadEvent) {
    if (!dirty.value) return
    e.preventDefault()
    e.returnValue = ''
  }
  onMounted(() => window.addEventListener('beforeunload', onUnload))
  onBeforeUnmount(() => window.removeEventListener('beforeunload', onUnload))

  return { dirty, markClean }
}
