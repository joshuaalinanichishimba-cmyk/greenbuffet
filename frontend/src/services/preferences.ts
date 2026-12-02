/**
 * Settings that belong to this device, not to the account: the colours,
 * text size, a sound for new notices, and which page opens after signing in.
 *
 * They live in this browser on purpose. The kitchen wall screen may want
 * large text and the counter normal text, even when the same person signs in
 * at both. Nothing here is a permission: the start page is only used if the
 * person's role may open it, and the server still checks every request.
 */
import { ref, watch } from 'vue'
import { applyTheme, savedTheme, type ThemeChoice } from './theme'

function read(key: string, fallback: string): string {
  try {
    return localStorage.getItem(key) ?? fallback
  } catch {
    return fallback
  }
}
function write(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* a private window keeps it until it closes */
  }
}

export const theme = ref<ThemeChoice>(savedTheme())
watch(theme, (t) => applyTheme(t))

export type TextSize = 'normal' | 'large' | 'larger'
export const textSize = ref<TextSize>(read('gb-text-size', 'normal') as TextSize)
const SIZES: Record<TextSize, string> = { normal: '', large: '106.25%', larger: '112.5%' }
export function applyTextSize(size: TextSize = textSize.value) {
  document.documentElement.style.fontSize = SIZES[size] ?? ''
}
watch(textSize, (s) => {
  write('gb-text-size', s)
  applyTextSize(s)
})

export const noticeSound = ref(read('gb-notice-sound', 'off') === 'on')
watch(noticeSound, (on) => write('gb-notice-sound', on ? 'on' : 'off'))

export const startPage = ref(read('gb-start-page', '/'))
watch(startPage, (p) => write('gb-start-page', p))

/** The pages a person may choose to open first, by what their role allows. */
export const START_PAGES: { path: string; label: string; needs: string[] }[] = [
  { path: '/', label: 'My home page', needs: [] },
  { path: '/till', label: 'The till', needs: ['pos.use'] },
  { path: '/kitchen', label: 'Kitchen display', needs: ['kitchen.view'] },
  { path: '/orders', label: 'Orders', needs: ['orders.view'] },
  { path: '/analytics', label: 'Business analytics', needs: ['analytics.view'] },
  { path: '/it', label: 'IT workspace', needs: ['it.view'] },
]

/** Where to go after signing in: the chosen page if the role allows it. */
export function landingPage(can: (code: string) => boolean): string {
  const chosen = START_PAGES.find((p) => p.path === startPage.value)
  return chosen && chosen.needs.every(can) ? chosen.path : '/'
}

/** A short, quiet two-note chime, made in the browser (no sound file). */
export function chime() {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
    const ctx = new AudioCtx()
    const now = ctx.currentTime
    for (const [freq, at] of [[880, 0], [1320, 0.14]] as const) {
      const osc = ctx.createOscillator()
      const gain = ctx.createGain()
      osc.frequency.value = freq
      gain.gain.setValueAtTime(0.0001, now + at)
      gain.gain.exponentialRampToValueAtTime(0.12, now + at + 0.02)
      gain.gain.exponentialRampToValueAtTime(0.0001, now + at + 0.22)
      osc.connect(gain).connect(ctx.destination)
      osc.start(now + at)
      osc.stop(now + at + 0.25)
    }
    window.setTimeout(() => ctx.close().catch(() => undefined), 800)
  } catch {
    /* no sound on this device */
  }
}
