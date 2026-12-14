/**
 * "Confirm that it is you" (1.49.0).
 *
 * Some changes (roles, security settings, approvals, backups, high-risk IT
 * repairs, removing a quick sign-in) need a recent proof that the person at
 * the screen is the account holder. The server decides when; it answers 428
 * with code "confirm_identity". The API client then calls confirmIdentity(),
 * which shows the dialog (ConfirmIdentity.vue) and resolves true once the
 * server has accepted a quick sign-in or the password (and, for management,
 * the emailed code). The original request is then sent again, once.
 *
 * Only one dialog at a time: requests that need it together share it.
 */
import { ref } from 'vue'

export const confirmAsk = ref<{ message: string } | null>(null)
let waiting: Promise<boolean> | null = null
let finish: ((ok: boolean) => void) | null = null

export function confirmIdentity(message: string): Promise<boolean> {
  if (waiting) return waiting
  waiting = new Promise<boolean>((resolve) => {
    finish = resolve
    const text = message.replace(/^Confirm (that )?it is you\.\s*/i, '').trim()
    confirmAsk.value = { message: text || 'For your security, confirm that it is you before making this change.' }
  })
  return waiting
}

/** Called by the dialog when the server accepted it (true) or it was cancelled. */
export function confirmDone(ok: boolean) {
  confirmAsk.value = null
  const f = finish
  finish = null
  waiting = null
  f?.(ok)
}
