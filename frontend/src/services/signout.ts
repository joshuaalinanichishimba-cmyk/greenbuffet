/**
 * Signing out safely.
 *
 * Before the session ends, the person is told about anything that would be
 * left behind: a sale open on the till, or offline sales on this device that
 * have not reached the server yet. Offline sales are never deleted by
 * signing out; they stay on this device and are sent the next time the same
 * person signs in here online. The dialog says so plainly, so nobody signs
 * out in a panic thinking the money is lost, or signs out without knowing.
 */
import { computed, ref } from 'vue'
import { busy as saleOpen } from './appUpdate'
import { waiting } from './offline'
import { session } from '../stores/session'

export const asking = ref(false)

export const unsent = computed(() => {
  const me = session.user.value?.id
  return waiting.value.filter((s) => s.state === 'waiting' && s.user_id === me).length
})
export const openSale = computed(() => saleOpen.value)

let done: (() => void) | null = null

/** Asks only when something would be left behind; otherwise signs out at once. */
export function askSignOut(after: () => void) {
  done = after
  if (unsent.value || openSale.value) asking.value = true
  else confirmSignOut()
}

export async function confirmSignOut() {
  asking.value = false
  await session.signOutEverywhere()
  done?.()
  done = null
}

export function cancelSignOut() {
  asking.value = false
  done = null
}
