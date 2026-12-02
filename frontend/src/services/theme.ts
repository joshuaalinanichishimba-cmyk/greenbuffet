/**
 * Light, dark, or whatever Windows is set to.
 *
 * The green (dark) look is the default on every device, so the system looks
 * the same on everyone's phone whatever their phone's own setting is. Each
 * screen can still choose light, or follow the device, from the account menu. It is a per-device setting on purpose: the kitchen
 * wall might want dark while the counter wants light.
 *
 * The choice is applied in main.ts before the first paint, so the screen
 * never flashes the wrong colours on the way in.
 */
export type ThemeChoice = 'system' | 'light' | 'dark'

const KEY = 'gb-theme'

export function savedTheme(): ThemeChoice {
  try {
    const value = localStorage.getItem(KEY)
    return value === 'light' || value === 'dark' || value === 'system' ? value : 'dark'
  } catch {
    return 'dark'
  }
}

export function applyTheme(choice: ThemeChoice) {
  const root = document.documentElement
  if (choice === 'system') delete root.dataset.theme
  else root.dataset.theme = choice
  try {
    localStorage.setItem(KEY, choice)
  } catch {
    /* a private window keeps the choice until it closes */
  }
}

/** Dark, then light, then the device's own setting, then back to dark. */
export function nextTheme(choice: ThemeChoice): ThemeChoice {
  return choice === 'dark' ? 'light' : choice === 'light' ? 'system' : 'dark'
}

export const THEME_LABELS: Record<ThemeChoice, string> = {
  system: 'Colours: match this device',
  light: 'Colours: always light',
  dark: 'Colours: green (dark)',
}
