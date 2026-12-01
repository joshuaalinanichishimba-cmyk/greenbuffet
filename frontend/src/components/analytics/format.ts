// How analytics values are written on screen. Money arrives in whole ngwee
// and is only divided here, for display. null always means "not available"
// and is never shown as 0.

export type Unit = 'ngwee' | 'percent' | 'tenths_percent' | 'count' | 'minutes' | 'ratio' | 'hours' | 'qty' | 'text' | 'date'

export function fmt(value: unknown, unit: string, compact = false): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value !== 'number') {
    if (unit === 'date' && typeof value === 'string') return day(value)
    return String(value)
  }
  switch (unit) {
    case 'ngwee': {
      const k = value / 100
      const sign = k < 0 ? '−' : ''
      const abs = Math.abs(k)
      if (compact && abs >= 1_000_000) return `${sign}K${(abs / 1_000_000).toFixed(1)}m`
      if (compact && abs >= 10_000) return `${sign}K${Math.round(abs / 1000)}k`
      return `${sign}K${abs.toLocaleString('en-GB', { minimumFractionDigits: compact ? 0 : 2, maximumFractionDigits: compact ? 0 : 2 })}`
    }
    case 'percent': return `${value.toLocaleString('en-GB', { maximumFractionDigits: 1 })}%`
    case 'tenths_percent': return `${(value / 10).toLocaleString('en-GB', { maximumFractionDigits: 1 })}%`
    case 'minutes': return `${value.toLocaleString('en-GB', { maximumFractionDigits: 1 })} min`
    case 'hours': return `${value.toLocaleString('en-GB', { maximumFractionDigits: 1 })} h`
    case 'ratio': return value.toLocaleString('en-GB', { maximumFractionDigits: 2 })
    case 'qty': return (value / 1000).toLocaleString('en-GB', { maximumFractionDigits: 3 })
    default: return value.toLocaleString('en-GB')
  }
}

export function day(iso: string): string {
  const d = new Date(iso.length <= 10 ? `${iso}T12:00:00` : iso)
  if (Number.isNaN(d.getTime())) return iso
  const withTime = iso.length > 10
  return d.toLocaleString('en-GB', withTime
    ? { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Africa/Lusaka' }
    : { day: '2-digit', month: 'short', year: 'numeric' })
}

export function changeText(change: { absolute: number | null; percent: number | null }, unit: string): string {
  if (change.absolute === null) return 'No comparison'
  if (change.absolute === 0) return 'No change'
  if (change.percent === null) return `${change.absolute > 0 ? 'Up' : 'Down'} ${fmt(Math.abs(change.absolute), unit)} from nothing`
  const pointsUnit = unit === 'percent' ? ' points' : ''
  if (unit === 'percent') return `${change.absolute > 0 ? 'Up' : 'Down'} ${Math.abs(change.absolute).toFixed(1)}${pointsUnit}`
  return `${change.percent > 0 ? 'Up' : 'Down'} ${Math.abs(change.percent).toLocaleString('en-GB', { maximumFractionDigits: 1 })}%`
}

// Fills a drill link template such as "orders?hour={x}" with the values of
// the element pressed.
export function fillDrill(template: string, values: Record<string, unknown>): string {
  return template.replace(/\{(\w+)\}/g, (_, k) => encodeURIComponent(String(values[k] ?? '')))
}

// Today's date in Kitwe, as YYYY-MM-DD. new Date().toISOString() gives the
// UTC date, which is still yesterday between midnight and 02:00 here.
export function lusakaToday(): string {
  return new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Lusaka' })
}
