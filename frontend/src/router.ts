import { createRouter, createWebHistory } from 'vue-router'
import { session } from './stores/session'
import { homeFor } from './services/home'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: () => import('./views/LoginView.vue'), meta: { public: true } },
    { path: '/receipt/:token', component: () => import('./views/PublicReceiptView.vue'), meta: { public: true, customer: true } },
    { path: '/demo', component: () => import('./views/DemoView.vue'), meta: { public: true } },
    { path: '/activate', component: () => import('./views/ActivateView.vue'), meta: { public: true } },
    { path: '/forgot-password', component: () => import('./views/ForgotPasswordView.vue'), meta: { public: true } },
    { path: '/reset-password', component: () => import('./views/ResetPasswordView.vue'), meta: { public: true } },
    { path: '/not-me', component: () => import('./views/NotMeView.vue'), meta: { public: true } },
    // How to install the app; staff open it before they have signed in.
    { path: '/install', component: () => import('./views/InstallView.vue'), meta: { public: true } },
    // Plain-language help for quick sign-in, trusted devices and the screen lock (1.49.0).
    { path: '/help/sign-in', component: () => import('./views/SignInHelpView.vue'), meta: { public: true } },
    // The offline sign-in (pass and PIN), used when the server cannot be reached.
    { path: '/offline-unlock', component: () => import('./views/OfflineUnlockView.vue'), meta: { public: true } },
    // This device: offline registration, the person's pass, and diagnostics.
    { path: '/device', component: () => import('./views/ThisDeviceView.vue'),
      meta: { anyOf: ['pos.use', 'offline.use', 'offline.manage', 'it.view'], offlineOk: true } },
    // Every offline device, for owners (and IT, read only).
    { path: '/devices', component: () => import('./views/OfflineDevicesView.vue'),
      meta: { anyOf: ['offline.manage', 'it.view'] } },
    { path: '/change-password', component: () => import('./views/ChangePasswordView.vue') },
    {
      path: '/',
      component: () => import('./views/HomeView.vue'),
      // The kitchen goes straight to its board, as in the demo.
      beforeEnter: () => {
        const home = homeFor(session.user.value?.role_id, session.permissions.value)
        return home === 'kitchen' ? '/kitchen' : home === 'analytics' ? '/analytics' : true
      },
    },
    // Profiles and the team (stage 23). Everyone has their own profile;
    // the directory and other people's profiles check permissions on the server.
    { path: '/profile/:tab?', component: () => import('./views/ProfileView.vue') },
    { path: '/team', component: () => import('./views/TeamView.vue') },
    { path: '/it/:section?/:id?', component: () => import('./views/ITView.vue'), meta: { permission: 'it.view' } },
    // Sign-in and devices (1.40.0): staff sign-in methods, PIN tills, resets, the rules.
    { path: '/team/sign-in', component: () => import('./views/StaffSignInView.vue'),
      meta: { anyOf: ['staff.manage', 'hr.manage', 'security.manage', 'offline.manage'] } },
    { path: '/team/:id/:tab?', component: () => import('./views/ProfileView.vue') },
    // The demo's Overview by name, for accounts whose home is something else.
    { path: '/overview', component: () => import('./views/DashboardView.vue') },
    {
      path: '/users',
      component: () => import('./views/UsersView.vue'),
      meta: { permission: 'staff.manage' },
    },
    {
      path: '/roles',
      component: () => import('./views/RolesView.vue'),
      meta: { permission: 'roles.manage' },
    },
    {
      path: '/till',
      component: () => import('./views/TillView.vue'),
      meta: { permission: 'pos.use' },
    },
    {
      path: '/kitchen',
      component: () => import('./views/KitchenView.vue'),
      meta: { permission: 'kitchen.read' },
    },
    {
      path: '/orders',
      component: () => import('./views/OrdersView.vue'),
      meta: { permission: 'orders.read' },
    },
    {
      path: '/customers',
      component: () => import('./views/CustomersView.vue'),
      meta: { permission: 'customers.read' },
    },
    {
      path: '/payments',
      component: () => import('./views/PaymentsView.vue'),
      meta: { permission: 'money.read' },
    },
    {
      path: '/end-of-day',
      component: () => import('./views/EndOfDayView.vue'),
      meta: { permission: 'money.read' },
    },
    {
      path: '/promotions',
      component: () => import('./views/PromotionsView.vue'),
      meta: { permission: 'promos.read' },
    },
    {
      path: '/feedback',
      component: () => import('./views/FeedbackView.vue'),
      meta: { permission: 'feedback.read' },
    },
    {
      path: '/settings',
      component: () => import('./views/SettingsView.vue'),
      meta: { permission: 'settings.read' },
    },
    {
      path: '/reports',
      component: () => import('./views/AnalyticsView.vue'),
      meta: { permission: 'reports.read' },
    },
    {
      path: '/reports/downloads',
      component: () => import('./views/ReportsView.vue'),
      meta: { permission: 'reports.read' },
    },
    {
      path: '/people',
      component: () => import('./views/PeopleView.vue'),
      meta: { permission: 'people.read' },
    },
    {
      path: '/payroll',
      component: () => import('./views/PayrollView.vue'),
      meta: { permission: 'payroll.read' },
    },
    {
      path: '/books',
      component: () => import('./views/BooksView.vue'),
      meta: { permission: 'books.read' },
    },
    {
      path: '/books/journal',
      component: () => import('./views/JournalView.vue'),
      meta: { permission: 'books.read' },
    },
    // The store-room home by name: the kitchen's first screen is its board,
    // so this is where the board's "Store room" link goes.
    {
      path: '/store-room',
      component: () => import('./views/StockHome.vue'),
      meta: { permission: 'stock.read' },
    },
    {
      path: '/stock',
      component: () => import('./views/StockView.vue'),
      meta: { permission: 'stock.read' },
    },
    {
      path: '/purchases',
      component: () => import('./views/PurchasesView.vue'),
      meta: { permission: 'stock.read' },
    },
    {
      path: '/menu',
      component: () => import('./views/MenuBoardView.vue'),
      meta: { permission: 'menu.read' },
    },
    {
      path: '/menu/items',
      component: () => import('./views/MenuView.vue'),
      meta: { permission: 'menu.read' },
    },
    {
      path: '/menu/choices',
      component: () => import('./views/ChoicesView.vue'),
      meta: { permission: 'menu.edit' },
    },
    {
      path: '/menu/ingredients',
      component: () => import('./views/IngredientsView.vue'),
      meta: { permission: 'menu.edit' },
    },
    {
      path: '/activity',
      component: () => import('./views/ActivityView.vue'),
      meta: { permission: 'audit.view' },
    },
    { path: '/expenses', component: () => import('./views/ExpensesView.vue'), meta: { anyOf: ['expenses.record', 'expenses.approve', 'books.view'] } },
    { path: '/expenses/month-end', component: () => import('./views/ExpensesView.vue'), meta: { anyOf: ['periods.close', 'books.view'] } },
    { path: '/safety/:section?', component: () => import('./views/SafetyView.vue'), meta: { anyOf: ['safety.record', 'safety.manage'] } },
    { path: '/rota', component: () => import('./views/RotaView.vue'), meta: { anyOf: ['attendance.clock', 'attendance.manage'] } },
    // Stage 28B: clocking corrections and overtime, bank reconciliation, and
    // the actions that need both owners. Owner approvals is open to anyone
    // signed in: owners see every request, others only their own.
    { path: '/hours', component: () => import('./views/HoursView.vue'), meta: { anyOf: ['attendance.clock', 'attendance.manage'] } },
    { path: '/bank', component: () => import('./views/BankView.vue'), meta: { anyOf: ['bank.reconcile', 'bank.approve'] } },
    // Business analytics: each section checks its own permission on the server.
    { path: '/analytics/:section?', component: () => import('./views/BusinessAnalyticsView.vue'),
      meta: { anyOf: ['analytics.view', 'analytics.finance', 'analytics.people', 'analytics.customers'] } },
    { path: '/owner-approvals', component: () => import('./views/OwnerApprovalsView.vue') },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  // The customer's receipt page needs nothing from the staff side: no
  // session check, no offline sign-in, no redirects (1.48.0).
  if (to.meta.customer) return true
  if (!session.ready.value) await session.restore()
  // Opened with the server out of reach: the offline sign-in, not the normal one.
  if (session.needsOfflineUnlock.value && !session.signedIn.value && to.path !== '/offline-unlock'
      && (to.path === '/login' || !to.meta.public)) {
    return { path: '/offline-unlock' }
  }
  if (to.meta.public) return true
  if (!session.signedIn.value) return { path: '/login' }
  // An offline sign-in reaches the till and this device's page, nothing else.
  if (session.offline.value) {
    return to.path === '/till' || to.meta.offlineOk ? true : { path: '/till' }
  }
  if (session.user.value?.must_change_password && to.path !== '/change-password') {
    return { path: '/change-password' }
  }
  // Owners must use two-step sign-in before anything else.
  if (session.user.value?.two_step_required && !to.path.startsWith('/profile/security')) {
    return { path: '/profile/security' }
  }
  if (to.path === '/team' && !session.canAny('team.view', 'staff.manage', 'hr.view', 'security.manage')) {
    return { path: '/' }
  }
  // The server enforces this too; hiding the page simply avoids a dead end.
  const anyOf = to.meta.anyOf as string[] | undefined
  if (anyOf && !session.canAny(...anyOf)) return { path: '/' }
  const needed = to.meta.permission as string | undefined
  if (needed === 'settings.read') {
    return session.canAny('settings.edit', 'menu.edit', 'books.view', 'hr.view', 'purchases.manage', 'pos.use', 'audit.view')
      ? true
      : { path: '/' }
  }
  if (needed === 'reports.read') {
    return session.canAny('reports.view', 'books.view') ? true : { path: '/' }
  }
  if (needed === 'people.read') {
    return session.canAny('hr.view', 'hr.manage', 'payroll.view', 'attendance.clock') ? true : { path: '/' }
  }
  if (needed === 'payroll.read') {
    return session.canAny('payroll.view', 'payroll.manage') ? true : { path: '/' }
  }
  if (needed === 'books.read') {
    return session.canAny('books.view', 'reports.view') ? true : { path: '/' }
  }
  if (needed === 'stock.read') {
    return session.canAny('inventory.view', 'purchases.manage', 'books.view', 'reports.view')
      ? true
      : { path: '/' }
  }
  if (needed === 'kitchen.read') {
    return session.canAny('kitchen.view', 'orders.view', 'pos.use') ? true : { path: '/' }
  }
  if (needed === 'money.read') {
    return session.canAny('reports.view', 'books.view', 'pos.use') ? true : { path: '/' }
  }
  if (needed === 'promos.read') {
    return session.canAny('promos.manage', 'pos.use') ? true : { path: '/' }
  }
  if (needed === 'feedback.read') {
    return session.canAny('feedback.view', 'pos.use') ? true : { path: '/' }
  }
  if (needed === 'deliveries.read') {
    return session.canAny('pos.use', 'orders.view', 'orders.update', 'dispatch.manage') ? true : { path: '/' }
  }
  if (needed === 'customers.read') {
    return session.canAny('customers.view', 'pos.use', 'orders.view') ? true : { path: '/' }
  }
  if (needed === 'catering.read') {
    return session.canAny('catering.manage', 'books.edit', 'books.view') ? true : { path: '/' }
  }
  if (needed === 'delivery.read') {
    return session.canAny('settings.edit', 'service.control', 'dispatch.manage') ? true : { path: '/' }
  }
  if (needed === 'orders.read') {
    return session.canAny('pos.use', 'orders.view', 'reports.view', 'books.view') ? true : { path: '/' }
  }
  if (needed === 'menu.read') {
    // Reading the menu is open to everyone who serves a customer; the server
    // applies the same list.
    const allowed = session.canAny('menu.edit', 'pos.use', 'orders.view', 'kitchen.view', 'inventory.view')
    return allowed ? true : { path: '/' }
  }
  if (needed && !session.can(needed)) return { path: '/' }
  return true
})

export default router
