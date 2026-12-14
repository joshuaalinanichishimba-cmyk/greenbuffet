/**
 * The business's own details (name, location, phones), as the owner set them
 * under Settings. Every printed page and customer screen reads them from here,
 * so changing the location in Settings changes it everywhere at once.
 */
import { reactive } from 'vue'

export const business = reactive({ name: 'The Green Buffet', location: '', phones: [] as string[], loaded: false })

let pending: Promise<void> | null = null

export function loadBusiness(force = false): Promise<void> {
  if (business.loaded && !force) return Promise.resolve()
  if (pending && !force) return pending
  const base = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000/api/v1'
  pending = fetch(`${base}/business`)
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error('unavailable'))))
    .then((s: { name: string; location: string; phones: string[] }) => {
      business.name = s.name || 'The Green Buffet'
      business.location = s.location || ''
      business.phones = s.phones || []
      business.loaded = true
    })
    .catch(() => { /* offline: keep what we had */ })
    .finally(() => { pending = null })
  return pending
}

/** "The Green Buffet · <location from Settings>", or just the name when no location is set. */
export function businessLine(): string {
  return business.location ? `${business.name} · ${business.location}` : business.name
}
