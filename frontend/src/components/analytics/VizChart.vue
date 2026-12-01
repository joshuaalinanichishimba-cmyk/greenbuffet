<!--
  The charts of the analytics screens, drawn as plain SVG (no chart library is
  added to the app).

  Kinds: line, bar, stacked, heatmap, scatter, waterfall, forecast. Every kind
  has a hover tooltip and, where the section gave a drill link, pressing a
  mark opens the records behind it. Every chart can be shown as a table
  instead. Colours: at most three named series (green, blue, rose; checked
  for colour-blind separation in light and dark), a grey for "Other" and for
  the comparison period, which is also dashed. A heatmap uses one green from
  light to dark. Money is in ngwee and formatted only here.
-->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { fillDrill, fmt } from './format'

interface Series { name: string; values: (number | null)[]; compare?: boolean; other?: boolean }
export interface Chart {
  kind: string; title: string; unit: string; x?: string[]; y?: string[]; series?: Series[]; values?: number[][]
  counts?: number[][]; drill?: string | null; note?: string
  points?: { label: string; x: number; y: number; group: string | null }[]; x_label?: string; y_label?: string
  x_line?: number; y_line?: number | null
  steps?: { label: string; value: number }[]; total?: { label: string; value: number }
  actual?: (number | null)[]; forecast?: (number | null)[]; low?: (number | null)[]; high?: (number | null)[]; split?: number
}

const props = defineProps<{ chart: Chart }>()
const emit = defineEmits<{ drill: [string] }>()

const box = ref<HTMLElement | null>(null)
const width = ref(640)
const asTable = ref(false)
const hover = ref<{ x: number; y: number; lines: string[]; title: string } | null>(null)
let observer: ResizeObserver | null = null
onMounted(() => {
  observer = new ResizeObserver((entries) => { width.value = Math.max(260, entries[0].contentRect.width) })
  if (box.value) observer.observe(box.value)
})
onBeforeUnmount(() => observer?.disconnect())

const SLOTS = ['var(--viz-1)', 'var(--viz-2)', 'var(--viz-3)']
const GROUP_COLOUR: Record<string, string> = { star: 'var(--viz-1)', plowhorse: 'var(--viz-2)', puzzle: 'var(--viz-3)', dog: 'var(--viz-other)' }
const GROUP_LABEL: Record<string, string> = { star: 'Star', plowhorse: 'Plowhorse', puzzle: 'Puzzle', dog: 'Dog' }
const c = computed(() => props.chart)
const short = (v: number) => fmt(v, c.value.unit, true)
const full = (v: number | null | undefined) => fmt(v ?? null, c.value.unit)
const pad = { l: 56, r: 14, t: 12, b: 34 }
const H = 250

function colour(s: Series, i: number) {
  if (s.compare || s.other) return 'var(--viz-other)'
  return SLOTS[i % SLOTS.length]
}
const named = computed(() => (c.value.series ?? []).filter((s) => !s.compare && !s.other))

function nice(max: number) {
  if (max <= 0) return 1
  const p = Math.pow(10, Math.floor(Math.log10(max)))
  const n = max / p
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p
}
function ticks(min: number, max: number) {
  const top = nice(Math.max(max, 0))
  const bottom = min < 0 ? -nice(-min) : 0
  const step = (top - bottom) / 4
  return [0, 1, 2, 3, 4].map((i) => bottom + step * i)
}

// --- line / bar / stacked / forecast (x categories, one y axis) -------------
const xs = computed(() => c.value.x ?? [])
const innerW = computed(() => width.value - pad.l - pad.r)
const innerH = H - pad.t - pad.b
const horizontal = computed(() => c.value.kind === 'bar' && xs.value.length <= 12 && xs.value.some((x) => /[a-z]{3,}/i.test(x) && !/^\d{2}:\d{2}$/.test(x)) && !/^\d{4}-\d{2}/.test(xs.value[0] ?? ''))

const extent = computed(() => {
  let lo = 0, hi = 0
  const all: (number | null)[] = []
  if (c.value.kind === 'stacked') {
    xs.value.forEach((_, i) => { all.push((c.value.series ?? []).reduce((s, se) => s + Math.max(se.values[i] ?? 0, 0), 0)) })
  } else if (c.value.kind === 'forecast') {
    all.push(...(c.value.actual ?? []), ...(c.value.forecast ?? []), ...(c.value.high ?? []))
  } else {
    for (const s of c.value.series ?? []) all.push(...s.values)
  }
  for (const v of all) if (v !== null && v !== undefined) { lo = Math.min(lo, v); hi = Math.max(hi, v) }
  const t = ticks(lo, hi)
  return { min: t[0], max: t[4], ticks: t }
})
const yPos = (v: number) => pad.t + innerH - ((v - extent.value.min) / (extent.value.max - extent.value.min || 1)) * innerH
const xStep = computed(() => innerW.value / Math.max(xs.value.length, 1))
const xMid = (i: number) => pad.l + xStep.value * (i + 0.5)
const xLabelEvery = computed(() => Math.max(1, Math.ceil(xs.value.length / Math.max(2, Math.floor(innerW.value / 70)))))
function xLabel(s: string) {
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    const d = new Date(`${s}T12:00:00`)
    return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
  }
  return s.length > 12 ? `${s.slice(0, 11)}…` : s
}

function path(values: (number | null)[]) {
  let d = ''
  let pen = false
  values.forEach((v, i) => {
    if (v === null || v === undefined) { pen = false; return }
    d += `${pen ? 'L' : 'M'}${xMid(i).toFixed(1)},${yPos(v).toFixed(1)} `
    pen = true
  })
  return d
}
function dots(values: (number | null)[]) {
  const many = values.length > 20
  return values.map((v, i) => i).filter((i) => {
    if (values[i] === null || values[i] === undefined) return false
    const alone = (values[i - 1] ?? null) === null && (values[i + 1] ?? null) === null
    return alone || !many
  })
}
const band = computed(() => {
  const lo = c.value.low ?? [], hi = c.value.high ?? []
  const idx = lo.map((v, i) => (v !== null && hi[i] !== null ? i : -1)).filter((i) => i >= 0)
  if (idx.length < 2) return ''
  const top = idx.map((i) => `${xMid(i).toFixed(1)},${yPos(hi[i] as number).toFixed(1)}`)
  const bot = idx.slice().reverse().map((i) => `${xMid(i).toFixed(1)},${yPos(lo[i] as number).toFixed(1)}`)
  return `M${top.join(' L')} L${bot.join(' L')} Z`
})

function onMove(ev: MouseEvent) {
  const svg = (ev.currentTarget as SVGElement).getBoundingClientRect()
  const px = ev.clientX - svg.left
  const i = Math.floor((px - pad.l) / xStep.value)
  if (i < 0 || i >= xs.value.length) { hover.value = null; return }
  const lines: string[] = []
  if (c.value.kind === 'forecast') {
    const a = c.value.actual?.[i], f = c.value.forecast?.[i]
    if (a !== null && a !== undefined) lines.push(`Actual: ${full(a)}`)
    if (f !== null && f !== undefined) lines.push(`Forecast: ${full(f)}`)
    const lo = c.value.low?.[i], hi = c.value.high?.[i]
    if (lo !== null && lo !== undefined && hi !== null && hi !== undefined) lines.push(`Range: ${full(lo)} to ${full(hi)}`)
  } else {
    for (const s of c.value.series ?? []) lines.push(`${s.name}: ${full(s.values[i])}`)
    if (c.value.kind === 'stacked') lines.push(`Total: ${full((c.value.series ?? []).reduce((t, s) => t + (s.values[i] ?? 0), 0))}`)
  }
  hover.value = { x: xMid(i), y: ev.clientY - svg.top, lines, title: xLabel(xs.value[i]) === xs.value[i] ? xs.value[i] : fullX(xs.value[i]) }
  hoverIndex.value = i
}
const hoverIndex = ref(-1)
function fullX(s: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(s) ? new Date(`${s}T12:00:00`).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }) : s
}
function leave() { hover.value = null; hoverIndex.value = -1 }
function clickX(i: number) {
  if (!c.value.drill) return
  emit('drill', fillDrill(c.value.drill, { x: xs.value[i], key: xs.value[i] }))
}

// --- horizontal bars --------------------------------------------------------
const hb = computed(() => {
  const s = (c.value.series ?? [])[0]
  const vals = s ? s.values.map((v) => v ?? 0) : []
  const max = Math.max(...vals, 0) || 1
  const labelW = Math.min(170, Math.max(90, width.value * 0.3))
  const barW = width.value - labelW - 90
  return { vals, max, labelW, barW, rowH: 30 }
})

// --- heatmap ---------------------------------------------------------------
const heat = computed(() => {
  const vals = c.value.values ?? []
  const max = Math.max(...vals.flat(), 0) || 1
  const labelW = 40
  const cw = Math.max(16, (width.value - labelW - 8) / Math.max(xs.value.length, 1))
  const ch = 26
  return { vals, max, labelW, cw, ch, h: ch * (c.value.y?.length ?? 0) + 30 }
})
function heatFill(v: number) {
  if (!v) return 'var(--viz-empty)'
  const share = 12 + Math.round((v / heat.value.max) * 88)
  return `color-mix(in oklab, var(--viz-1) ${share}%, var(--paper))`
}
function heatHover(ev: MouseEvent, yi: number, xi: number) {
  const box = (ev.currentTarget as SVGElement).closest('svg')!.getBoundingClientRect()
  const v = heat.value.vals[yi][xi]
  hover.value = { x: ev.clientX - box.left, y: ev.clientY - box.top, title: `${c.value.y?.[yi]} ${xs.value[xi]}`,
                  lines: [`Sales: ${full(v)}`, `Orders: ${c.value.counts?.[yi]?.[xi] ?? 0}`] }
}
function heatClick(yi: number, xi: number) {
  if (c.value.drill) emit('drill', fillDrill(c.value.drill, { x: xs.value[xi], y: c.value.y?.[yi] }))
}

// --- scatter ---------------------------------------------------------------
const sc = computed(() => {
  const pts = c.value.points ?? []
  const xmax = nice(Math.max(...pts.map((p) => p.x), c.value.x_line ?? 0, 1))
  const ymaxRaw = Math.max(...pts.map((p) => p.y), c.value.y_line ?? 0, 1)
  const yminRaw = Math.min(...pts.map((p) => p.y), 0)
  const ymax = nice(ymaxRaw), ymin = yminRaw < 0 ? -nice(-yminRaw) : 0
  const X = (v: number) => pad.l + (v / xmax) * innerW.value
  const Y = (v: number) => pad.t + innerH - ((v - ymin) / (ymax - ymin || 1)) * innerH
  return { pts, xmax, ymax, ymin, X, Y }
})
function dotHover(ev: MouseEvent, p: { label: string; x: number; y: number; group: string | null }) {
  const box = (ev.currentTarget as SVGElement).closest('svg')!.getBoundingClientRect()
  hover.value = { x: ev.clientX - box.left, y: ev.clientY - box.top, title: p.label,
                  lines: [`Sold: ${p.x}`, `Contribution each: ${full(p.y)}`, p.group ? GROUP_LABEL[p.group] : ''].filter(Boolean) }
}

// --- waterfall -------------------------------------------------------------
const wf = computed(() => {
  const steps = c.value.steps ?? []
  let run = 0
  const bars = steps.map((s, i) => {
    const from = i === 0 ? 0 : run
    run = i === 0 ? s.value : run + s.value
    return { label: s.label, value: s.value, from, to: run, first: i === 0 }
  })
  const total = c.value.total
  if (total) bars.push({ label: total.label, value: total.value, from: 0, to: total.value, first: true })
  const all = bars.flatMap((b) => [b.from, b.to])
  const t = ticks(Math.min(...all, 0), Math.max(...all, 0))
  const Y = (v: number) => pad.t + innerH - ((v - t[0]) / (t[4] - t[0] || 1)) * innerH
  const step = innerW.value / Math.max(bars.length, 1)
  return { bars, t, Y, step }
})

// --- table view --------------------------------------------------------------
const tableRows = computed(() => {
  const k = c.value.kind
  if (k === 'heatmap') return (c.value.y ?? []).map((y, yi) => [y, ...(c.value.values?.[yi] ?? []).map((v) => full(v))])
  if (k === 'scatter') return (c.value.points ?? []).map((p) => [p.label, String(p.x), full(p.y), p.group ? GROUP_LABEL[p.group] : '—'])
  if (k === 'waterfall') return [...(c.value.steps ?? []), ...(c.value.total ? [c.value.total] : [])].map((s) => [s.label, full(s.value)])
  if (k === 'forecast') return xs.value.map((x, i) => [x, full(c.value.actual?.[i]), full(c.value.forecast?.[i]), full(c.value.low?.[i]), full(c.value.high?.[i])])
  return xs.value.map((x, i) => [x, ...(c.value.series ?? []).map((s) => full(s.values[i]))])
})
const tableHead = computed(() => {
  const k = c.value.kind
  if (k === 'heatmap') return ['', ...xs.value]
  if (k === 'scatter') return ['Item', c.value.x_label ?? 'x', c.value.y_label ?? 'y', 'Class']
  if (k === 'waterfall') return ['Step', 'Amount']
  if (k === 'forecast') return ['Day', 'Actual', 'Forecast', 'Low', 'High']
  return ['', ...(c.value.series ?? []).map((s) => s.name)]
})
const empty = computed(() => {
  const k = c.value.kind
  if (k === 'heatmap') return !(c.value.values ?? []).flat().some((v) => v)
  if (k === 'scatter') return !(c.value.points ?? []).length
  if (k === 'waterfall') return !(c.value.steps ?? []).some((s) => s.value)
  if (k === 'forecast') return !(c.value.forecast ?? []).some((v) => v !== null) && !(c.value.actual ?? []).some((v) => v)
  return !(c.value.series ?? []).some((s) => s.values.some((v) => v))
})
</script>

<template>
  <figure ref="box" class="viz">
    <figcaption>
      <span class="title">{{ chart.title }}</span>
      <button class="toggle" @click="asTable = !asTable">{{ asTable ? 'Show chart' : 'Show as table' }}</button>
    </figcaption>
    <div v-if="named.length >= 2 || (chart.series ?? []).some((s) => s.compare || s.other) || chart.kind === 'scatter' || chart.kind === 'forecast'" class="legend">
      <template v-if="chart.kind === 'scatter'">
        <span v-for="(label, g) in GROUP_LABEL" :key="g"><i :style="{ background: GROUP_COLOUR[g] }" />{{ label }}</span>
      </template>
      <template v-else-if="chart.kind === 'forecast'">
        <span><i :style="{ background: 'var(--viz-1)' }" />Actual</span>
        <span><i class="dash" />Forecast</span>
        <span><i class="band" />Range of the same weekdays</span>
      </template>
      <template v-else>
        <span v-for="(s, i) in chart.series" :key="s.name">
          <i :class="{ dash: s.compare }" :style="s.compare ? {} : { background: colour(s, i) }" />{{ s.name }}
        </span>
      </template>
    </div>
    <p v-if="chart.note" class="note">{{ chart.note }}</p>

    <div v-if="empty" class="empty">Nothing recorded for this period.</div>

    <div v-else-if="asTable" class="table-wrap">
      <table>
        <thead><tr><th v-for="h in tableHead" :key="h">{{ h }}</th></tr></thead>
        <tbody><tr v-for="(r, i) in tableRows" :key="i"><td v-for="(v, j) in r" :key="j" :class="{ num: j > 0 }">{{ v }}</td></tr></tbody>
      </table>
    </div>

    <div v-else class="plot" @mouseleave="leave">
      <!-- horizontal bars -->
      <svg v-if="horizontal" :width="width" :height="hb.rowH * xs.length + 6" role="img" :aria-label="chart.title">
        <g v-for="(x, i) in xs" :key="x" class="row" :class="{ link: chart.drill }" @click="clickX(i)"
           @mousemove="(ev) => { const b = (ev.currentTarget as SVGElement).closest('svg')!.getBoundingClientRect(); hover = { x: ev.clientX - b.left, y: ev.clientY - b.top, title: x, lines: (chart.series ?? []).map((s) => `${s.name}: ${full(s.values[i])}`) } }">
          <rect :x="0" :y="i * hb.rowH" :width="width" :height="hb.rowH" fill="transparent" />
          <text :x="hb.labelW - 8" :y="i * hb.rowH + hb.rowH / 2 + 4" text-anchor="end" class="lab">{{ xLabel(x) }}</text>
          <rect :x="hb.labelW" :y="i * hb.rowH + 7" :width="Math.max((Math.max(hb.vals[i], 0) / hb.max) * hb.barW, hb.vals[i] ? 2 : 0)"
                :height="hb.rowH - 14" rx="4" :fill="colour((chart.series ?? [])[0], 0)" />
          <text :x="hb.labelW + Math.max((Math.max(hb.vals[i], 0) / hb.max) * hb.barW, 0) + 6" :y="i * hb.rowH + hb.rowH / 2 + 4" class="val">{{ short(hb.vals[i]) }}</text>
        </g>
      </svg>

      <!-- heatmap -->
      <svg v-else-if="chart.kind === 'heatmap'" :width="width" :height="heat.h" role="img" :aria-label="chart.title">
        <g v-for="(y, yi) in chart.y" :key="y">
          <text :x="heat.labelW - 6" :y="yi * heat.ch + heat.ch / 2 + 4" text-anchor="end" class="lab">{{ y }}</text>
          <rect v-for="(_, xi) in xs" :key="xi" :x="heat.labelW + xi * heat.cw + 1" :y="yi * heat.ch + 1"
                :width="heat.cw - 2" :height="heat.ch - 2" rx="3" :fill="heatFill(heat.vals[yi][xi])"
                :class="{ link: chart.drill && heat.vals[yi][xi] }" @mousemove="(ev) => heatHover(ev, yi, xi)" @click="heatClick(yi, xi)" />
        </g>
        <text v-for="(x, xi) in xs" v-show="xi % Math.max(1, Math.ceil(26 / heat.cw)) === 0" :key="x"
              :x="heat.labelW + xi * heat.cw + heat.cw / 2" :y="heat.h - 8" text-anchor="middle" class="lab">{{ x.slice(0, 2) }}</text>
      </svg>

      <!-- scatter -->
      <svg v-else-if="chart.kind === 'scatter'" :width="width" :height="H" role="img" :aria-label="chart.title">
        <line v-for="t in 5" :key="t" :x1="pad.l" :x2="width - pad.r" :y1="sc.Y(sc.ymin + ((sc.ymax - sc.ymin) / 4) * (t - 1))" :y2="sc.Y(sc.ymin + ((sc.ymax - sc.ymin) / 4) * (t - 1))" class="grid" />
        <text v-for="t in 5" :key="'y' + t" :x="pad.l - 6" :y="sc.Y(sc.ymin + ((sc.ymax - sc.ymin) / 4) * (t - 1)) + 4" text-anchor="end" class="lab">{{ short(sc.ymin + ((sc.ymax - sc.ymin) / 4) * (t - 1)) }}</text>
        <line v-if="chart.x_line" :x1="sc.X(chart.x_line)" :x2="sc.X(chart.x_line)" :y1="pad.t" :y2="pad.t + innerH" class="ref" />
        <line v-if="chart.y_line !== null && chart.y_line !== undefined" :x1="pad.l" :x2="width - pad.r" :y1="sc.Y(chart.y_line)" :y2="sc.Y(chart.y_line)" class="ref" />
        <circle v-for="p in sc.pts" :key="p.label" :cx="sc.X(p.x)" :cy="sc.Y(p.y)" r="6" :fill="GROUP_COLOUR[p.group ?? 'dog']"
                stroke="var(--paper)" stroke-width="2" :class="{ link: chart.drill }"
                @mousemove="(ev) => dotHover(ev, p)" @click="chart.drill && emit('drill', fillDrill(chart.drill, { label: p.label }))" />
        <text v-for="t in 5" :key="'x' + t" :x="sc.X((sc.xmax / 4) * (t - 1))" :y="pad.t + innerH + 14" text-anchor="middle" class="lab">{{ Math.round((sc.xmax / 4) * (t - 1)) }}</text>
        <text :x="pad.l + innerW / 2" :y="H - 4" text-anchor="middle" class="lab">{{ chart.x_label }}</text>
        <text :x="width - pad.r" :y="pad.t + 10" text-anchor="end" class="lab">{{ chart.y_label }} ↑</text>
      </svg>

      <!-- waterfall -->
      <svg v-else-if="chart.kind === 'waterfall'" :width="width" :height="H" role="img" :aria-label="chart.title">
        <line v-for="t in wf.t" :key="t" :x1="pad.l" :x2="width - pad.r" :y1="wf.Y(t)" :y2="wf.Y(t)" class="grid" :class="{ zero: t === 0 }" />
        <text v-for="t in wf.t" :key="'l' + t" :x="pad.l - 6" :y="wf.Y(t) + 4" text-anchor="end" class="lab">{{ short(t) }}</text>
        <g v-for="(b, i) in wf.bars" :key="b.label">
          <rect :x="pad.l + i * wf.step + wf.step * 0.18" :width="wf.step * 0.64"
                :y="Math.min(wf.Y(b.from), wf.Y(b.to))" :height="Math.max(Math.abs(wf.Y(b.from) - wf.Y(b.to)), 1)" rx="4"
                :fill="b.first ? 'var(--viz-1)' : b.value < 0 ? 'var(--viz-neg)' : 'var(--viz-2)'"
                @mousemove="(ev) => { const bx = (ev.currentTarget as SVGElement).closest('svg')!.getBoundingClientRect(); hover = { x: ev.clientX - bx.left, y: ev.clientY - bx.top, title: b.label, lines: [full(b.value)] } }" />
          <text :x="pad.l + i * wf.step + wf.step / 2" :y="H - 18" text-anchor="middle" class="lab">{{ xLabel(b.label) }}</text>
          <text :x="pad.l + i * wf.step + wf.step / 2" :y="Math.min(wf.Y(b.from), wf.Y(b.to)) - 4" text-anchor="middle" class="val">{{ b.value < 0 ? '−' : '' }}{{ short(Math.abs(b.value)) }}</text>
        </g>
      </svg>

      <!-- line, columns, stacked columns, forecast -->
      <svg v-else :width="width" :height="H" role="img" :aria-label="chart.title" @mousemove="onMove">
        <line v-for="t in extent.ticks" :key="t" :x1="pad.l" :x2="width - pad.r" :y1="yPos(t)" :y2="yPos(t)" class="grid" :class="{ zero: t === 0 }" />
        <text v-for="t in extent.ticks" :key="'t' + t" :x="pad.l - 6" :y="yPos(t) + 4" text-anchor="end" class="lab">{{ short(t) }}</text>
        <text v-for="(x, i) in xs" v-show="i % xLabelEvery === 0" :key="'x' + i" :x="xMid(i)" :y="H - 12" text-anchor="middle" class="lab">{{ xLabel(x) }}</text>

        <template v-if="chart.kind === 'bar'">
          <g v-for="(s, si) in chart.series" :key="s.name">
            <rect v-for="(v, i) in s.values" :key="i" :class="{ link: chart.drill }" @click="clickX(i)"
                  :x="pad.l + xStep * i + xStep * 0.15 + (xStep * 0.7 / (chart.series ?? []).length) * si + 1"
                  :width="Math.max(xStep * 0.7 / (chart.series ?? []).length - 2, 1)"
                  :y="Math.min(yPos(v ?? 0), yPos(0))" :height="Math.abs(yPos(v ?? 0) - yPos(0))" rx="3" :fill="colour(s, si)" />
          </g>
        </template>
        <template v-else-if="chart.kind === 'stacked'">
          <g v-for="(x, i) in xs" :key="x">
            <template v-for="(s, si) in chart.series" :key="s.name">
              <rect :x="pad.l + xStep * i + xStep * 0.2" :width="xStep * 0.6"
                    :y="yPos((chart.series ?? []).slice(0, si + 1).reduce((t, q) => t + Math.max(q.values[i] ?? 0, 0), 0))"
                    :height="Math.max(yPos(0) - yPos(Math.max(s.values[i] ?? 0, 0)) - 2, 0)" :fill="colour(s, si)" />
            </template>
          </g>
        </template>
        <template v-else-if="chart.kind === 'forecast'">
          <path :d="band" class="band-fill" />
          <line v-if="chart.split" :x1="xMid(chart.split) - xStep / 2" :x2="xMid(chart.split) - xStep / 2" :y1="pad.t" :y2="pad.t + innerH" class="ref" />
          <path :d="path(chart.actual ?? [])" fill="none" stroke="var(--viz-1)" stroke-width="2" />
          <path :d="path(chart.forecast ?? [])" fill="none" stroke="var(--viz-other)" stroke-width="2" stroke-dasharray="5 4" />
        </template>
        <template v-else>
          <path v-for="(s, si) in chart.series" :key="s.name" :d="path(s.values)" fill="none" :stroke="colour(s, si)"
                stroke-width="2" :stroke-dasharray="s.compare ? '5 4' : undefined" stroke-linejoin="round" />
          <!-- Points are drawn where a value stands alone (a single day, or a
               day between gaps), so it never disappears for want of a line. -->
          <template v-for="(s, si) in chart.series" :key="'p' + s.name">
            <circle v-for="i in dots(s.values)" :key="i" :cx="xMid(i)" :cy="yPos(s.values[i] as number)" r="4"
                    :fill="s.compare ? 'var(--paper)' : colour(s, si)" :stroke="colour(s, si)" stroke-width="2" />
          </template>
        </template>
        <line v-if="hoverIndex >= 0" :x1="xMid(hoverIndex)" :x2="xMid(hoverIndex)" :y1="pad.t" :y2="pad.t + innerH" class="cross" />
        <rect v-if="chart.drill && chart.kind !== 'bar'" :x="pad.l" :y="pad.t" :width="innerW" :height="innerH" fill="transparent" class="link"
              @click="clickX(hoverIndex)" />
      </svg>

      <div v-if="hover" class="tip" :style="{ left: `${Math.min(hover.x + 12, width - 190)}px`, top: `${Math.max(hover.y - 10, 0)}px` }">
        <b>{{ hover.title }}</b>
        <span v-for="l in hover.lines" :key="l">{{ l }}</span>
        <span v-if="chart.drill" class="hint">Press to see the records</span>
      </div>
    </div>
  </figure>
</template>

<style scoped>
.viz { margin: 0; background: var(--paper); border: 1px solid var(--line); border-radius: var(--radius); padding: .9rem 1rem;
  min-width: 0; --viz-1: #1F8A3B; --viz-2: #257DE0; --viz-3: #D1477F; --viz-other: #8A938B; --viz-neg: #B3261E; --viz-empty: #F1F3EE; }
:global(:root[data-theme="dark"]) .viz { --viz-1: #2FA84B; --viz-2: #4F9BF0; --viz-3: #E8659B; --viz-other: #8FA392; --viz-neg: #FF8A80; --viz-empty: #183522; }
@media (prefers-color-scheme: dark) {
  :global(:root:not([data-theme="light"])) .viz { --viz-1: #2FA84B; --viz-2: #4F9BF0; --viz-3: #E8659B; --viz-other: #8FA392; --viz-neg: #FF8A80; --viz-empty: #183522; }
}
figcaption { display: flex; justify-content: space-between; align-items: baseline; gap: .6rem; margin-bottom: .4rem; }
.title { font-weight: 700; color: var(--ink); }
.toggle { border: 0; background: none; color: var(--green-deep); font-size: .8rem; font-weight: 700; cursor: pointer; white-space: nowrap; min-height: 28px; }
.legend { display: flex; flex-wrap: wrap; gap: .3rem 1rem; font-size: .8rem; color: var(--ink); margin-bottom: .4rem; }
.legend i { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: .35rem; vertical-align: -1px; }
.legend i.dash { background: repeating-linear-gradient(90deg, var(--viz-other) 0 5px, transparent 5px 8px); height: 3px; vertical-align: 3px; }
.legend i.band { background: color-mix(in oklab, var(--viz-other) 25%, transparent); }
.note { margin: 0 0 .3rem; font-size: .78rem; color: var(--muted); }
.plot { position: relative; overflow: hidden; }
svg { display: block; }
.grid { stroke: var(--line); stroke-width: 1; }
.grid.zero { stroke: var(--muted); }
.ref { stroke: var(--muted); stroke-dasharray: 4 4; }
.cross { stroke: var(--muted); stroke-width: 1; }
.lab { fill: var(--muted); font-size: 11px; }
.val { fill: var(--ink); font-size: 11px; font-variant-numeric: tabular-nums; }
.band-fill { fill: color-mix(in oklab, var(--viz-other) 22%, transparent); }
.link { cursor: pointer; }
.row:hover rect:first-child { fill: var(--leaf-soft); }
.tip { position: absolute; pointer-events: none; background: var(--ink); color: var(--paper); border-radius: 8px; padding: .4rem .55rem;
  font-size: .78rem; display: flex; flex-direction: column; gap: .1rem; min-width: 140px; max-width: 220px; z-index: 2; box-shadow: var(--shadow); }
.tip .hint { opacity: .75; font-size: .72rem; }
.empty { color: var(--muted); font-size: .9rem; padding: 1.4rem 0; text-align: center; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: .82rem; }
th, td { text-align: left; padding: .35rem .5rem; border-bottom: 1px solid var(--line); white-space: nowrap; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
</style>
