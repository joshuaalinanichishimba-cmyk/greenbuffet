/**
 * The service worker and app updates, as the screens see them.
 *
 * A new version downloads by itself and then waits (see public/sw.js). This
 * file notices that, so the shell can show "A new version is ready", and
 * applies it only when asked. The till sets `busy` while a sale is open, and
 * the update button stays disabled until that sale is saved.
 */
import { ref } from 'vue'

export const updateReady = ref(false)
export const workerState = ref<'none' | 'registering' | 'active' | 'unsupported' | 'failed'>('none')
export const busy = ref(false)
let registration: ServiceWorkerRegistration | null = null

function watchFor(reg: ServiceWorkerRegistration) {
  registration = reg
  if (reg.waiting && navigator.serviceWorker.controller) updateReady.value = true
  reg.addEventListener('updatefound', () => {
    const next = reg.installing
    next?.addEventListener('statechange', () => {
      if (next.state === 'installed' && navigator.serviceWorker.controller) updateReady.value = true
    })
  })
}

export function registerWorker() {
  // A customer opening their receipt from a QR code is not installing the
  // staff app: no service worker, nothing cached on their phone (1.48.0).
  if (window.location.pathname.startsWith('/receipt/')) {
    workerState.value = 'unsupported'
    return
  }
  if (!('serviceWorker' in navigator)) {
    workerState.value = 'unsupported'
    return
  }
  workerState.value = 'registering'
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').then((reg) => {
      workerState.value = 'active'
      watchFor(reg)
      // Looks for a new version every half hour while the app stays open.
      window.setInterval(() => reg.update().catch(() => undefined), 30 * 60_000)
    }, () => (workerState.value = 'failed'))
    let reloading = false
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (reloading || !updateReady.value) return
      reloading = true
      window.location.reload()
    })
  })
}

/** Applies a waiting update now. Refused while a sale is open. */
export function applyUpdate(): boolean {
  if (busy.value || !registration?.waiting) return false
  registration.waiting.postMessage('skip-waiting')
  return true
}

/** The cache version the running worker uses, for the diagnostics page. */
export function workerVersion(): Promise<string> {
  return new Promise((resolve) => {
    const ctrl = navigator.serviceWorker?.controller
    if (!ctrl) return resolve('none')
    const channel = new MessageChannel()
    const t = window.setTimeout(() => resolve('no answer'), 2000)
    channel.port1.onmessage = (e) => {
      window.clearTimeout(t)
      resolve(String(e.data))
    }
    ctrl.postMessage('version', [channel.port2])
  })
}
