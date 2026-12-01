/**
 * Installing the system as an app on a phone, tablet or computer.
 *
 * Chrome, Edge, Samsung Internet and the other Android browsers offer their
 * own install prompt, which they hand to the page through the
 * beforeinstallprompt event. It has to be caught as early as possible, so
 * main.ts calls listenForInstall() before the app is mounted, and the page
 * shows its own Install button that opens that prompt.
 *
 * Safari on iPhone and iPad has no such prompt. There the only way is Share,
 * then Add to Home Screen, so the install page shows those steps instead.
 *
 * Every browser refuses to install a site that is not on https (localhost is
 * the one exception). When the system is opened by a plain http address on
 * the restaurant's network, the page says so rather than showing a button
 * that cannot work.
 */
import { computed, ref } from 'vue'

interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

const promptEvent = ref<InstallPromptEvent | null>(null)
const installedNow = ref(false)

function runningAsApp(): boolean {
  if (typeof window === 'undefined') return false
  const standalone = window.matchMedia?.('(display-mode: standalone)').matches
    || window.matchMedia?.('(display-mode: fullscreen)').matches
    || window.matchMedia?.('(display-mode: minimal-ui)').matches
  // Safari on iPhone says so in its own way.
  const iosStandalone = (navigator as Navigator & { standalone?: boolean }).standalone === true
  return Boolean(standalone || iosStandalone)
}

export type Platform = 'iphone' | 'android' | 'windows' | 'mac' | 'other'

function detectPlatform(): Platform {
  const ua = navigator.userAgent
  // iPads ask for the desktop site and report themselves as a Mac with touch.
  if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return 'iphone'
  if (/Android/.test(ua)) return 'android'
  if (/Windows/.test(ua)) return 'windows'
  if (/Macintosh/.test(ua)) return 'mac'
  return 'other'
}

function detectBrowser(): 'safari' | 'chrome' | 'edge' | 'samsung' | 'firefox' | 'other' {
  const ua = navigator.userAgent
  if (/SamsungBrowser/.test(ua)) return 'samsung'
  if (/Edg\//.test(ua)) return 'edge'
  if (/Firefox|FxiOS/.test(ua)) return 'firefox'
  if (/CriOS|Chrome/.test(ua)) return 'chrome'
  if (/Safari/.test(ua)) return 'safari'
  return 'other'
}

export function listenForInstall(): void {
  window.addEventListener('beforeinstallprompt', (event) => {
    // Keep the browser's own small banner from appearing at a bad moment,
    // for example in the middle of a sale; the Install button opens it.
    event.preventDefault()
    promptEvent.value = event as InstallPromptEvent
  })
  window.addEventListener('appinstalled', () => {
    installedNow.value = true
    promptEvent.value = null
  })
}

export const install = {
  platform: detectPlatform(),
  browser: detectBrowser(),
  /** Already opened from the home screen or the app list. */
  installed: computed(() => installedNow.value || runningAsApp()),
  /** The browser has offered its install prompt, so one tap installs. */
  canPrompt: computed(() => promptEvent.value !== null),
  /** https, or localhost: the only places a browser will install from. */
  secure: typeof window !== 'undefined' && window.isSecureContext,

  async prompt(): Promise<'accepted' | 'dismissed' | 'unavailable'> {
    const event = promptEvent.value
    if (!event) return 'unavailable'
    await event.prompt()
    const { outcome } = await event.userChoice
    // A prompt can only be used once; the browser sends a fresh one later.
    promptEvent.value = null
    if (outcome === 'accepted') installedNow.value = true
    return outcome
  },
}
