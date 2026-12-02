/**
 * Recipe quantities.
 *
 * The database stores thousandths of the ingredient's own unit, so an
 * ingredient bought by the kilogram records 180 for 180 g, one bought by the
 * litre records 150 for 150 ml, and one counted singly records 1000 for one.
 * The kitchen types grams, millilitres or a count; these two functions are the
 * only place that translation happens.
 */

/** Units that are counted rather than weighed or poured. */
export const COUNTED = ['each', 'bottle', 'can', 'packet', 'sachet', 'tray', 'box', 'bag', 'bunch', 'loaf', 'dozen', 'roll']

/** Every unit, with how people say it, for the pickers. */
export const UNIT_CHOICES: { value: string; label: string; group: string }[] = [
  { value: 'kg', label: 'Kilograms (kg)', group: 'Weighed' },
  { value: 'g', label: 'Grams (g)', group: 'Weighed' },
  { value: 'l', label: 'Litres (l)', group: 'Poured' },
  { value: 'ml', label: 'Millilitres (ml)', group: 'Poured' },
  { value: 'each', label: 'Pieces (eggs, avocados, wraps)', group: 'Counted' },
  { value: 'bottle', label: 'Bottles (drinks, sauces)', group: 'Counted' },
  { value: 'can', label: 'Cans', group: 'Counted' },
  { value: 'packet', label: 'Packets', group: 'Counted' },
  { value: 'sachet', label: 'Sachets', group: 'Counted' },
  { value: 'tray', label: 'Trays', group: 'Counted' },
  { value: 'box', label: 'Boxes', group: 'Counted' },
  { value: 'bag', label: 'Bags', group: 'Counted' },
  { value: 'bunch', label: 'Bunches', group: 'Counted' },
  { value: 'loaf', label: 'Loaves', group: 'Counted' },
  { value: 'dozen', label: 'Dozens', group: 'Counted' },
  { value: 'roll', label: 'Rolls (foil, cling film)', group: 'Counted' },
]

const PLURAL: Record<string, [string, string]> = {
  each: ['piece', 'pieces'], bottle: ['bottle', 'bottles'], can: ['can', 'cans'], packet: ['packet', 'packets'],
  sachet: ['sachet', 'sachets'], tray: ['tray', 'trays'], box: ['box', 'boxes'], bag: ['bag', 'bags'],
  bunch: ['bunch', 'bunches'], loaf: ['loaf', 'loaves'], dozen: ['dozen', 'dozen'], roll: ['roll', 'rolls'],
}

/** "bottle" or "bottles", "piece" or "pieces"; kg, l and the rest as they are. */
export function unitName(unit: string, howMany = 2): string {
  const words = PLURAL[unit]
  if (!words) return unit
  return Math.abs(howMany) === 1 ? words[0] : words[1]
}

/** What the person should type for this ingredient, in words. */
export function entryUnit(unit: string): string {
  if (unit === 'kg' || unit === 'g') return 'g'
  if (unit === 'l' || unit === 'ml') return 'ml'
  return 'how many'
}

export function toMilli(unit: string, typed: string | number): number | null {
  // A number box hands back a number, a text box a string: both are fine.
  const text = String(typed ?? '').trim()
  const value = Number(text)
  if (!text || !Number.isFinite(value) || value <= 0) return null
  // Bought by the kilo or the litre: what is typed is already thousandths.
  if (unit === 'kg' || unit === 'l') return Math.round(value)
  return Math.round(value * 1000)
}

export function fromMilli(unit: string, quantityMilli: number): string {
  if (unit === 'kg' || unit === 'l') return String(quantityMilli)
  return String(quantityMilli / 1000)
}

/**
 * A stock amount for reading, in the unit it is bought in: 1.25 kg, 3 l, 12.
 * Stock levels are kept in thousandths of that unit, like recipe lines.
 */
export function stockAmount(unit: string, quantityMilli: number): string {
  const value = quantityMilli / 1000
  // Weights under a kilogram read better in grams, and the same for litres.
  if ((unit === 'kg' || unit === 'l') && Math.abs(value) > 0 && Math.abs(value) < 1) {
    return `${Math.round(quantityMilli).toLocaleString('en-ZM')} ${unit === 'kg' ? 'g' : 'ml'}`
  }
  const shown = value.toLocaleString('en-ZM', { maximumFractionDigits: 2 })
  return `${shown} ${unitName(unit, value)}`
}

/**
 * An amount with the supplier's pack beside it, for buying:
 * "48 bottles (2 crates)". Only when the amount is whole packs or more.
 */
export function packAmount(unit: string, quantityMilli: number, packName: string, packSizeMilli: number): string {
  const plain = stockAmount(unit, quantityMilli)
  if (!packName || packSizeMilli <= 1000 || quantityMilli < packSizeMilli) return plain
  const packs = quantityMilli / packSizeMilli
  const shown = packs.toLocaleString('en-ZM', { maximumFractionDigits: 1 })
  return `${plain} (${shown} ${packName}${packs === 1 || /s$/.test(packName) ? '' : 's'})`
}
