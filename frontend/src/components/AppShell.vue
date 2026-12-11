<!--
  The frame around every signed-in screen, built to the demo's measurements:
  a 252px forest-green sidebar with the bowl logo, the screens grouped under
  Today, Money, Business and Setup, the signed-in person at the bottom, and a
  white top bar with order search, the date and the kitchen's wait time.

  The demo has no till and no back office. The till sits first under Today,
  because this is a point of sale; everything the demo does not have sits in
  its own Back office group below the demo's four, so the demo's part of the
  sidebar reads exactly as it did.

  On a phone the sidebar slides in from the left behind a menu button, as the
  demo's does.
-->
<script lang="ts">
// Shared by every page's header (see loadWait).
const waitCache: { at: number; minutes: number | null } = { at: 0, minutes: null }
</script>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { session } from '../stores/session'
import { api, serverWaking } from '../services/api'
import Icon from './Icon.vue'
import AccountMenu from './AccountMenu.vue'
import Avatar from './Avatar.vue'
import logoMark from '../assets/logo-mark.png'
import InstallBanner from './InstallBanner.vue'
import { homeFor, type HomeKind } from '../services/home'
import { lastSyncError, reachable, syncing, waiting } from '../services/offline'
import { applyUpdate, busy as saleOpen, updateReady } from '../services/appUpdate'
import { THEME_LABELS, nextTheme } from '../services/theme'
import { theme } from '../services/preferences'
import { askSignOut } from '../services/signout'

const router = useRouter()

// Offline sales on this device: this person's, and anyone else's still
// waiting for them to sign in.
const mineWaiting = computed(() => waiting.value.filter((s) => s.user_id === session.user.value?.id && s.state === 'waiting').length)
const mineProblems = computed(() => waiting.value.filter((s) => s.user_id === session.user.value?.id && s.state === 'problem').length)
const othersWaiting = computed(() => waiting.value.filter((s) => s.user_id !== session.user.value?.id).length)
const down = computed(() => !session.connected.value || !reachable.value)
// One word for the connection, from the server actually answering, never
// from the Wi-Fi alone. Green only when the server answers and nothing is
// stuck.
const link = computed(() => {
  if (session.offline.value && reachable.value) return { word: 'Sign in online to send', tone: 'warn' }
  if (session.offline.value || down.value) return { word: 'Offline', tone: 'bad' }
  if (serverWaking.value) return { word: 'Server starting', tone: 'busy' }
  if (mineProblems.value) return { word: 'Action needed', tone: 'warn' }
  if (syncing.value) return { word: 'Sending', tone: 'busy' }
  if (lastSyncError.value && mineWaiting.value) return { word: 'Send failed, retrying', tone: 'warn' }
  if (mineWaiting.value) return { word: `${mineWaiting.value} to send`, tone: 'busy' }
  return { word: 'Online', tone: 'good' }
})
const offlineUntil = computed(() => session.offlineUntil.value
  ? new Date(session.offlineUntil.value).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '')
function goOnline() {
  session.leaveOffline()
  router.replace('/login')
}
const can = (...codes: string[]) => session.canAny(...codes)

// The first link is each account's own home, named for what it holds.
const home = computed(() => homeFor(session.user.value?.role_id, session.permissions.value))
const HOME_LABELS: Record<HomeKind, string> = {
  overview: 'Overview', system: 'System', money: 'Money', cashier: 'My till', stock: 'Store room', kitchen: 'Overview', it: 'IT workspace', analytics: 'Business analytics',
}

interface Link { to: string; label: string; icon: string; show: boolean; also?: string[] }

const groups = computed(() =>
  [
    {
      name: 'Today',
      links: [
        { to: '/', label: HOME_LABELS[home.value], icon: 'home', show: home.value !== 'kitchen' && home.value !== 'analytics' },
        { to: '/overview', label: 'Business overview', icon: 'chart', show: home.value !== 'overview' && can('reports.view') },
        { to: '/till', label: 'Till', icon: 'till', show: can('pos.use') },
        { to: '/orders', label: 'Orders', icon: 'receipt', show: can('pos.use', 'orders.view', 'reports.view') },
        { to: '/kitchen', label: 'Kitchen display', icon: 'flame', show: can('kitchen.view', 'orders.view', 'pos.use') },
        { to: '/safety', label: 'Food safety', icon: 'thermometer', show: can('safety.record', 'safety.manage'), also: ['/safety'] },
        { to: '/rota', label: can('attendance.manage') ? 'Rota' : 'My rota', icon: 'calendar', show: can('attendance.clock', 'attendance.manage') },
      ],
    },
    {
      name: 'Money',
      links: [
        { to: '/payments', label: 'Payments', icon: 'card', show: can('reports.view', 'books.view') },
        { to: '/end-of-day', label: 'End of day', icon: 'calendarCheck', show: can('reports.view', 'books.view') },
        { to: '/analytics', label: 'Business analytics', icon: 'chart', show: can('analytics.view', 'analytics.finance', 'analytics.people', 'analytics.customers') },
        { to: '/reports', label: 'Sales analytics', icon: 'chart', show: can('reports.view', 'books.view'), also: ['/reports/downloads'] },
        { to: '/expenses', label: 'Spending', icon: 'coins', show: can('expenses.record', 'expenses.approve', 'books.view', 'periods.close'), also: ['/expenses/month-end'] },
        { to: '/bank', label: 'Bank reconciliation', icon: 'cash', show: can('bank.reconcile', 'bank.approve') },
      ],
    },
    {
      name: 'Business',
      links: [
        { to: '/menu', label: 'Menu', icon: 'menu', show: can('menu.edit', 'kitchen.view', 'inventory.view'), also: ['/menu/choices', '/menu/ingredients'] },
        { to: '/promotions', label: 'Promotions', icon: 'tag', show: can('promos.manage') },
        { to: '/stock', label: 'Inventory', icon: 'box', show: can('inventory.view', 'purchases.manage'), also: ['/purchases'] },
        { to: '/feedback', label: 'Feedback', icon: 'star', show: can('feedback.view') },
      ],
    },
    {
      name: 'Setup',
      links: [
        { to: '/team', label: 'Team', icon: 'users', show: can('team.view', 'security.manage'), also: ['/team'] },
        { to: '/users', label: 'Staff & roles', icon: 'shield', show: can('staff.manage', 'roles.manage'), also: ['/roles'] },
        { to: '/team/sign-in', label: 'Sign-in and devices', icon: 'phone', show: can('staff.manage', 'hr.manage', 'security.manage', 'offline.manage') },
        { to: '/owner-approvals', label: 'Owner approvals', icon: 'lock', show: session.user.value?.role_id === 'owner' },
        { to: '/settings', label: 'Settings', icon: 'sliders', show: can('settings.edit', 'menu.edit', 'books.view', 'audit.view'), also: ['/activity'] },
      ],
    },
    {
      name: 'Back office',
      links: [
        { to: '/customers', label: 'Customers & stamps', icon: 'customers', show: can('customers.view', 'pos.use', 'orders.view') },
        { to: '/books', label: 'The books', icon: 'book', show: can('books.view', 'reports.view') },
        { to: '/books/journal', label: 'Journal', icon: 'journal', show: can('books.view', 'reports.view') },
        { to: '/people', label: can('hr.view', 'hr.manage', 'attendance.manage') ? 'Staff clocking' : 'My clocking', icon: 'clock', show: can('hr.view', 'hr.manage', 'attendance.clock') },
        { to: '/payroll', label: 'Payroll', icon: 'wallet', show: can('payroll.view', 'payroll.manage') },
        { to: '/hours', label: can('attendance.manage') ? 'Hours and overtime' : 'My hours', icon: 'clock', show: can('attendance.clock', 'attendance.manage') },
      ],
    },
    {
      // The technical side, kept apart from the business screens.
      name: 'Technical',
      links: [
        { to: '/it', label: 'IT workspace', icon: 'device', show: can('it.view'), also: ['/it'] },
        { to: '/devices', label: 'Offline devices', icon: 'shield', show: can('offline.manage', 'it.view') },
        { to: '/device', label: 'This device', icon: 'device', show: can('pos.use', 'offline.use', 'offline.manage', 'it.view') },
      ],
    },
  ]
    .map((g) => ({ ...g, links: (g.links as Link[]).filter((l) => l.show) }))
    .filter((g) => g.links.length),
)

function isActive(link: Link) {
  const here = router.currentRoute.value.path
  if (link.to === '/') return here === '/'
  if (here === link.to) return true
  return (link.also ?? []).some((p) => here === p || here.startsWith(p + '/'))
}


const today = new Date().toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })

// The wait a customer at the counter is told: the base preparation time
// plus two minutes for every order already in the kitchen, as in the demo.
// The header is part of every page, so it is rebuilt on each page change.
// The figure is kept for the whole app (not per page) for 30 seconds, so
// moving between pages does not ask the server again; it is only asked for
// by roles the server would answer (others got a refusal every 30 seconds
// before 1.37.0), and not while the app is hidden.
const WAIT_PERMS = ['pos.use', 'orders.view', 'reports.view', 'books.view', 'kitchen.view']
const waitMinutes = ref<number | null>(waitCache.minutes)
const showsWait = computed(() => session.canAny(...WAIT_PERMS) && !session.offline.value)
async function loadWait(force = false) {
  if (!showsWait.value || document.visibilityState === 'hidden') return
  if (!force && Date.now() - waitCache.at < 25_000) {
    waitMinutes.value = waitCache.minutes
    return
  }
  waitCache.at = Date.now()
  try {
    const status = await api.get<{ wait_minutes: number }>('/dashboard/service')
    waitCache.minutes = status.wait_minutes
  } catch {
    waitCache.minutes = null
  }
  waitMinutes.value = waitCache.minutes
}
function onVisible() {
  if (document.visibilityState === 'visible') loadWait()
}

const query = ref('')
// On a phone the search is a magnifier button that opens a full-width box,
// so the back button, connection and account never get squeezed.
const searchOpen = ref(false)
const searchBox = ref<HTMLInputElement | null>(null)
async function openSearch() {
  searchOpen.value = true
  await new Promise((r) => setTimeout(r))
  searchBox.value?.focus()
}
function findOrder() {
  const term = query.value.trim()
  searchOpen.value = false
  if (!term) return
  router.push({ path: '/orders', query: { q: term } })
  query.value = ''
}

const drawerOpen = ref(false)
watch(() => router.currentRoute.value.path, () => (drawerOpen.value = false))

// A quiet warning before an eight-hour shift token runs out mid-sale.
const minutesLeft = ref<number | null>(null)
let timer: number | undefined
function tick() {
  const at = session.expiresAt.value
  minutesLeft.value = at ? Math.round((at - Date.now()) / 60000) : null
}

onMounted(() => {
  tick()
  loadWait()
  timer = window.setInterval(() => {
    tick()
    loadWait()
  }, 30000)
  document.addEventListener('visibilitychange', onVisible)
})
onUnmounted(() => {
  window.clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisible)
})

// The full search hint does not fit a phone's top bar; a short one does.
const narrowQuery = window.matchMedia('(max-width: 600px)')
const narrowTop = ref(narrowQuery.matches)
const onNarrow = (e: MediaQueryListEvent) => { narrowTop.value = e.matches }
narrowQuery.addEventListener('change', onNarrow)
onUnmounted(() => narrowQuery.removeEventListener('change', onNarrow))

function cycleTheme() {
  theme.value = nextTheme(theme.value)
}
const themeIcon = computed(() => (theme.value === 'light' ? 'sun' : theme.value === 'dark' ? 'moon' : 'monitor'))

function signOut() {
  askSignOut(() => router.replace('/login'))
}
// A made-up account opened from the private demo link: back to the list.
const isDemo = computed(() => !!session.user.value?.demo)
function switchDemo() {
  // Back to the private link's list if that is how they came; otherwise to
  // the sign-in page, which lists the demo accounts when the server shows them.
  let viaLink = false
  try { viaLink = !!sessionStorage.getItem('gb-demo-key') } catch { /* no storage */ }
  askSignOut(() => router.replace(viaLink ? '/demo' : '/login'))
}

// Back: the previous page in this app, or the home page when there is none
// (a page opened from a link or a notice). The installed app has no browser
// back button, so this is the way back on a phone or tablet.
const route = useRoute()
// Not on the main screens the side menu itself leads to (the menu is the
// way between those); on every other page (a tab, a detail, a sub-page, the
// profile) it is there.
const segments = computed(() => route.path.split('/').filter(Boolean))
const menuPages = computed(() => new Set(groups.value.flatMap((g) => g.links.map((l) => l.to))))
const showBack = computed(() => route.path !== '/' && (!!route.meta.back || !menuPages.value.has(route.path)))
// Where Back goes with no history to return to: the page one level up, if
// there is one this person may open; otherwise home. Never a loop.
function parentPath(): string {
  const parts = [...segments.value]
  while (parts.length > 1) {
    parts.pop()
    const path = '/' + parts.join('/')
    const found = router.resolve(path)
    if (found.matched.length && !found.matched.some((m) => m.path.includes(':pathMatch')) && found.path !== route.path) return path
  }
  return '/'
}
function goBack() {
  const prev = window.history.state?.back
  if (typeof prev === 'string' && prev.startsWith('/') && prev !== route.fullPath && !prev.startsWith('/login')) router.back()
  else router.push(parentPath())
}
</script>

<template>
  <div class="shell" :class="{ open: drawerOpen }">
    <aside class="side" aria-label="Main">
      <div class="brand">
        <img :src="logoMark" alt="" width="40" height="31" />
        <div>
          <b>The Green Buffet</b>
          <span>Operations</span>
        </div>
        <button class="close" aria-label="Close menu" @click="drawerOpen = false">
          <Icon name="close" />
        </button>
      </div>

      <nav>
        <section v-for="g in groups" :key="g.name">
          <p class="group">{{ g.name }}</p>
          <RouterLink
            v-for="l in g.links"
            :key="l.to"
            :to="l.to"
            class="nav"
            :class="{ on: isActive(l) }"
          >
            <Icon :name="l.icon" />
            <span>{{ l.label }}</span>
          </RouterLink>
        </section>
      </nav>

      <div class="me">
        <RouterLink to="/profile" class="me-link" aria-label="My profile">
          <Avatar v-if="session.user.value" :user-id="session.user.value.id" :name="session.user.value.name"
                  :photo-id="session.user.value.photo_id" :size="38" />
        </RouterLink>
        <div class="me-text">
          <b>{{ session.user.value?.name }}</b>
          <span>{{ session.user.value?.role_label }}</span>
        </div>
        <button class="out" :aria-label="THEME_LABELS[theme]" :title="THEME_LABELS[theme]" @click="cycleTheme">
          <Icon :name="themeIcon" />
        </button>
        <button class="out" aria-label="Sign out" title="Sign out" @click="signOut">
          <Icon name="logout" />
        </button>
      </div>
    </aside>

    <div class="scrim" @click="drawerOpen = false" />

    <div class="body">
      <header class="top">
        <button class="burger" aria-label="Open menu" @click="drawerOpen = true">
          <Icon name="burger" />
        </button>
        <button v-if="showBack" class="back" aria-label="Back" title="Back to the previous page" @click="goBack">
          <Icon name="back" />
          <span>Back</span>
        </button>
        <button class="search-btn" aria-label="Find an order" @click="openSearch"><Icon name="search" :size="20" /></button>
        <form class="search" :class="{ open: searchOpen }" role="search" @submit.prevent="findOrder">
          <Icon name="search" :size="18" />
          <input
            ref="searchBox"
            v-model="query"
            @blur="!query && (searchOpen = false)"
            type="search"
            :placeholder="narrowTop ? 'Order number or name' : 'Find an order, e.g. 1402 or a name'"
            aria-label="Find an order"
          />
        </form>
        <span class="date">{{ today }}</span>
        <RouterLink v-if="waitMinutes !== null" to="/kitchen" class="open-pill">
          <span class="live" />
          Open · {{ waitMinutes }} min wait
        </RouterLink>
        <RouterLink to="/device" class="link-chip" :class="link.tone" :title="'Connection: ' + link.word">
          <span class="dot" aria-hidden="true" />{{ link.word }}
        </RouterLink>
        <AccountMenu class="acct-slot" />
      </header>

      <p v-if="session.offline.value" class="offline" role="status">
        <template v-if="reachable">
          The internet is back. Finish the sale on screen, then
          <button class="linkish" :disabled="saleOpen" @click="goOnline">sign in online</button> so the
          offline sales are sent.
        </template>
        <template v-else>
          Offline sign-in: cash sales only, until {{ offlineUntil }}. Everything else waits for the connection.
        </template>
      </p>
      <p v-if="updateReady" class="offline queued" role="status">
        A new version of the system is ready. Updating keeps your work and any offline sales.
        <template v-if="down">It installs once the connection is back.</template>
        <button v-else class="linkish" :disabled="saleOpen" @click="applyUpdate()">{{ saleOpen ? 'Finish the sale first' : 'Update now' }}</button>
      </p>

      <p v-if="down && !session.offline.value" class="offline" role="status">
        No connection to the server. Reconnecting…
        <template v-if="can('pos.use')"> The till keeps taking <b>cash</b> sales on this device<template v-if="mineWaiting">; {{ mineWaiting }} waiting to send</template>.
          <RouterLink v-if="route.path !== '/till'" to="/till">Open the till</RouterLink></template>
        <template v-else> What is on screen is kept; nothing is sent twice.</template>
      </p>
      <p v-else-if="mineWaiting || mineProblems || othersWaiting" class="offline queued" role="status">
        <template v-if="mineWaiting">{{ syncing ? 'Sending' : 'Waiting to send' }} {{ mineWaiting }} offline sale{{ mineWaiting === 1 ? '' : 's' }}. </template>
        <template v-if="mineProblems">{{ mineProblems }} offline sale{{ mineProblems === 1 ? '' : 's' }} need{{ mineProblems === 1 ? 's' : '' }} a manager: <RouterLink to="/till">see the till</RouterLink>. </template>
        <template v-if="othersWaiting">{{ othersWaiting }} from someone else, sent when they next sign in on this device.</template>
      </p>

      <p v-if="minutesLeft !== null && minutesLeft <= 15" class="expiry">
        Your sign-in ends in {{ Math.max(minutesLeft, 0) }} minutes. Sign in again to carry on.
      </p>

      <p v-if="isDemo" class="demo-strip" role="status">
        <Icon name="info" :size="16" />
        <span>Demo account with made-up data. Accounts, passwords, email and settings cannot be changed.</span>
        <button type="button" class="btn small ghost" @click="switchDemo">Switch demo account</button>
      </p>

      <main class="page">
        <InstallBanner compact class="shell-install" />
        <slot />
      </main>
    </div>
  </div>
</template>

<style scoped>
.shell-install { margin-bottom: 1rem; }
.shell { display: grid; grid-template-columns: 252px minmax(0, 1fr); min-height: 100vh; }

/* ---- the connection chip ---- */
.link-chip { display: inline-flex; align-items: center; gap: .4rem; padding: .25rem .65rem; border-radius: 999px;
  font-size: .8rem; font-weight: 700; text-decoration: none; border: 1px solid var(--line); color: var(--ink);
  background: var(--paper); white-space: nowrap; }
.link-chip .dot { width: .55rem; height: .55rem; border-radius: 50%; background: var(--muted); }
.link-chip.good .dot { background: var(--green); }
.link-chip.busy .dot { background: var(--warn); }
.link-chip.warn { border-color: var(--warn); color: var(--warn); }
.link-chip.warn .dot { background: var(--warn); }
.link-chip.bad { border-color: var(--danger); color: var(--danger); }
.link-chip.bad .dot { background: var(--danger); }
.linkish { border: 0; background: none; padding: 0; font: inherit; font-weight: 700; text-decoration: underline;
  color: inherit; cursor: pointer; }
.linkish:disabled { cursor: not-allowed; opacity: .7; }

/* ---- the sidebar, as measured from the demo ---- */
.side {
  position: sticky; top: 0; height: 100vh; overflow-y: auto;
  background:
    radial-gradient(120% 40% at 0% 100%, rgba(156, 219, 90, .14), transparent 60%),
    var(--forest);
  color: #f6f3ec;
  padding: 1.1rem .8rem .9rem;
  display: flex; flex-direction: column; gap: .9rem;
  scrollbar-width: thin; scrollbar-color: rgba(255, 255, 255, .18) transparent;
}
.brand { display: flex; align-items: center; gap: .75rem; padding: 0 .4rem .4rem; }
.brand img { width: 40px; height: auto; background: #f6f3ec; padding: 5px; border-radius: 12px; display: block; }
.brand b { display: block; font-family: var(--display); font-weight: 800; font-size: .98rem; color: #f6f3ec; line-height: 1.1; }
.brand span { display: block; font-size: .78rem; font-weight: 700; color: var(--sprout); margin-top: .1rem; }
.close { display: none; margin-left: auto; background: none; border: 0; color: #f6f3ec; padding: .3rem; border-radius: 8px; }

nav { display: grid; gap: .9rem; }
nav section { display: grid; gap: .15rem; }
.group { margin: 0 0 .2rem; padding: 0 .75rem; font-size: .72rem; font-weight: 800; color: rgba(246, 243, 236, .5); letter-spacing: .02em; }
.nav {
  display: flex; align-items: center; gap: .75rem;
  padding: .55rem .75rem; border-radius: 12px;
  color: #dce8d9; text-decoration: none; font-weight: 600; font-size: .95rem;
  position: relative;
}
.nav:hover { background: rgba(255, 255, 255, .06); color: #fff; }
.nav.on { background: rgba(166, 217, 106, .16); color: #fff; }
.nav.on::before {
  content: ''; position: absolute; left: -.8rem; top: .45rem; bottom: .45rem;
  width: 4px; border-radius: 0 4px 4px 0; background: var(--sprout);
}
.nav :deep(svg) { flex: none; opacity: .92; }

.me {
  margin-top: auto; display: flex; align-items: center; gap: .65rem;
  background: rgba(255, 255, 255, .06); border-radius: 14px; padding: .6rem .65rem;
}
.avatar {
  width: 36px; height: 36px; border-radius: 50%; flex: none;
  display: grid; place-items: center;
  background: var(--sprout); color: #0f2a14; font-weight: 800; font-size: .85rem;
}
.me-text { min-width: 0; line-height: 1.25; }
.me-text b { display: block; font-size: .92rem; font-weight: 700; color: #f6f3ec; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.me-text span { display: block; font-size: .78rem; color: rgba(246, 243, 236, .7); }
.me-text + .out { margin-left: auto; }
.out { background: none; border: 0; color: rgba(246, 243, 236, .8); padding: .35rem; border-radius: 8px; }
.out:hover { background: rgba(255, 255, 255, .1); color: #fff; }

/* ---- the top bar ---- */
.body { min-width: 0; display: flex; flex-direction: column; }
.top {
  position: sticky; top: 0; z-index: 20;
  display: flex; align-items: center; gap: 1rem;
  padding: .7rem 2rem;
  background: color-mix(in srgb, var(--paper) 88%, transparent);
  backdrop-filter: saturate(1.4) blur(10px);
  border-bottom: 1px solid var(--line);
}
.burger { display: none; background: none; border: 0; padding: .35rem; color: var(--ink); border-radius: 8px; }
.search {
  display: flex; align-items: center; gap: .55rem;
  flex: 0 1 380px; min-width: 0;
  padding: .55rem .85rem; border-radius: 12px;
  border: 1.5px solid var(--line); background: var(--paper); color: var(--muted);
}
.search:focus-within { border-color: var(--green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 25%, transparent); }
.search input { border: 0; background: transparent; padding: 0; min-height: 0; width: 100%; color: var(--ink); box-shadow: none; }
.search input:focus { box-shadow: none; }
.date { margin-left: auto; color: var(--muted); font-weight: 600; font-size: .92rem; white-space: nowrap; }
.open-pill {
  display: inline-flex; align-items: center; gap: .45rem;
  padding: .4rem .8rem; border-radius: 999px;
  background: var(--ok-soft); color: var(--green-deep);
  font-size: .85rem; font-weight: 800; text-decoration: none; white-space: nowrap;
}
.live { width: 8px; height: 8px; border-radius: 50%; background: var(--green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 25%, transparent); }
.back { display: inline-flex; align-items: center; gap: .2rem; min-height: 40px; padding: 0 .7rem 0 .45rem; border-radius: 999px;
  border: 1px solid var(--line); background: transparent; color: var(--ink); font-weight: 700; cursor: pointer; flex: none; }
.back:hover { background: var(--leaf-soft); }
.offline { margin: 0; padding: .55rem 2rem; background: var(--warn-soft); color: var(--warn); font-size: .88rem; font-weight: 700; }
.offline.queued { background: var(--panel); color: var(--ink); border-bottom: 1px solid var(--line); font-weight: 600; }
.offline a { color: inherit; }
.me-link { display: inline-flex; border-radius: 50%; }
.expiry { margin: 0; padding: .55rem 2rem; background: var(--warn-soft); color: var(--warn); font-size: .88rem; }

.page { padding: 1.4rem 2rem 5rem; max-width: 1220px; width: 100%; }
/* Big office screens and TVs: use the extra width for more cards per row
   instead of leaving half the screen empty. */
@media (min-width: 1500px) { .page { max-width: 1560px; } }
@media (min-width: 2200px) { .page { max-width: 1880px; } }

.scrim { display: none; }

/* ---- phones and small tablets: the sidebar becomes a drawer ---- */
@media (max-width: 900px) {
  .shell { grid-template-columns: minmax(0, 1fr); }
  .side {
    position: fixed; z-index: 50; left: 0; top: 0; bottom: 0; width: min(290px, 86vw); height: auto;
    transform: translateX(-102%); transition: transform .22s ease;
    padding-top: calc(1.1rem + env(safe-area-inset-top, 0px));
  }
  .shell.open .side { transform: none; }
  .shell.open .scrim { display: block; position: fixed; inset: 0; z-index: 40; background: rgba(10, 25, 14, .45); }
  .close, .burger { display: inline-grid; place-items: center; }
  .top { padding: .6rem max(1rem, env(safe-area-inset-left, 0px)); gap: .6rem; }
  .date { display: none; }
  .search { flex: 1 1 auto; }
  .acct-slot { margin-left: auto; }
  .offline { padding: .55rem 1rem; }
  .back span { display: none; }
  .back { padding: 0 .45rem; }
  .page { padding: 1.1rem max(1rem, env(safe-area-inset-left, 0px)) 4rem; }
}
@media (max-width: 520px) {
  .open-pill { padding: .35rem .6rem; font-size: .78rem; }
}
.search-btn { display: none; }
@media (max-width: 600px) {
  .top { position: relative; }
  .search-btn { display: inline-grid; place-items: center; width: 40px; height: 40px; border-radius: 999px;
    border: 1px solid var(--line); background: transparent; color: var(--ink); cursor: pointer; flex: none; }
  .search { display: none; }
  .search.open { display: flex; position: absolute; left: .6rem; right: .6rem; top: 50%; transform: translateY(-50%);
    z-index: 30; background: var(--paper); }
}
@media (max-width: 460px) {
  .open-pill { display: none; }
}
/* The smallest phones: the connection chip keeps its coloured dot and drops
   its word, so the account button stays on screen. */
@media (max-width: 380px) {
  .top { gap: .4rem; }
  .link-chip { font-size: 0; gap: 0; padding: .55rem; }
  .link-chip .dot { margin: 0; }
}
.demo-strip {
  display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin: 0 0 0.75rem;
  padding: 0.5rem 0.75rem; border-radius: 10px; font-size: 0.9rem;
  background: var(--leaf-soft); color: var(--ink); border: 1px solid var(--line);
}
.demo-strip span { flex: 1 1 14rem; }
</style>
