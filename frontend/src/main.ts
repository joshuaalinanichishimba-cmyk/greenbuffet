import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
// The demo's two typefaces, bundled with the app rather than fetched from
// Google, so the till looks the same with the internet down.
import '@fontsource/montserrat/700.css'
import '@fontsource/montserrat/800.css'
import '@fontsource/montserrat/900.css'
import '@fontsource/karla/400.css'
import '@fontsource/karla/500.css'
import '@fontsource/karla/600.css'
import '@fontsource/karla/700.css'
import '@fontsource/karla/800.css'
import './styles.css'
import { applyTheme, savedTheme } from './services/theme'
import { applyTextSize } from './services/preferences'
import { listenForInstall } from './services/install'
import { registerWorker } from './services/appUpdate'
import { reconnectThermal } from './services/thermal'
// Loaded early so offline sales are signed with this device's key from the
// first one.
import './services/offlineDevice'

// Before anything is drawn, so the screen never flashes the wrong theme.
applyTheme(savedTheme())
applyTextSize()
// The browser offers its install prompt once, early; it is kept for the
// Install button on the install page.
listenForInstall()

createApp(App).use(createPinia()).use(router).mount('#app')

// The service worker lets the screens open with the network down and makes
// the system installable as an app. Only in the built system: in development
// it would keep stale copies of files that change on every save. Browsers
// only allow it on https or on localhost.
if (import.meta.env.PROD) registerWorker()
// A receipt printer connected before is reconnected quietly (Chrome and Edge).
reconnectThermal().catch(() => undefined)
