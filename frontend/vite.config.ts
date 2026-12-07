import { readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { defineConfig, loadEnv, type Plugin } from 'vite'
import vue from '@vitejs/plugin-vue'

/**
 * After a build, writes the list of every built file into the service worker,
 * so the whole system (every screen, not only the ones already opened) is on
 * the device after the first visit. The list also changes the worker's own
 * text, which is how browsers notice there is a new version to install.
 */
function offlineFileList(): Plugin {
  return {
    name: 'gb-offline-file-list',
    apply: 'build',
    closeBundle() {
      const dist = resolve(__dirname, 'dist')
      const files = readdirSync(resolve(dist, 'assets'))
        // Every font comes in two formats and every browser here reads woff2,
        // so the older format is left to be fetched only if ever asked for.
        .filter((f) => !f.endsWith('.woff') && !/-(cyrillic|vietnamese|greek)/.test(f))
        .map((f) => `/assets/${f}`)
      const worker = resolve(dist, 'sw.js')
      // Each build gets its own cache name, so an old cache is always cleared
      // when the new worker takes over, even if nobody remembered to change
      // the version written in sw.js.
      const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 12)
      const text = readFileSync(worker, 'utf8')
        .replace('const BUILT = []', `const BUILT = ${JSON.stringify(files)}`)
        .replace(/const VERSION = '([^']+)'/, `const VERSION = '$1-${stamp}'`)
      writeFileSync(worker, text)
    },
  }
}

/**
 * Puts a Content Security Policy into the built page.
 *
 * When the API serves the page itself it sends this policy as a header. On
 * Vercel the page comes from a different address than the API, so the page
 * has to say which API address it may talk to, and that address is only known
 * at build time (VITE_API_BASE_URL). Everything else is the same strict policy
 * the API uses: only this site's own scripts, no plug-ins, no outside forms.
 * The frame and clickjacking rules cannot go in a page tag; vercel.json sends
 * those as headers.
 */
function pagePolicy(apiBase: string): Plugin {
  let api = "'self'"
  if (/^https?:\/\//.test(apiBase)) {
    const origin = new URL(apiBase).origin
    // The kitchen screen opens a live socket to the same API.
    api = `'self' ${origin} ${origin.replace(/^http/, 'ws')}`
  } else {
    api = "'self' ws: wss:"
  }
  const policy = [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self' data:",
    "img-src 'self' data: blob:",
    `connect-src ${api}`,
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
    "manifest-src 'self'",
    "worker-src 'self'",
  ].join('; ')
  return {
    name: 'gb-page-policy',
    apply: 'build',
    transformIndexHtml(html) {
      return html.replace('<meta charset="UTF-8" />',
        `<meta charset="UTF-8" />\n    <meta http-equiv="Content-Security-Policy" content="${policy}" />`)
    },
  }
}

/**
 * Where the built screens send their requests. A build with no address falls
 * back to http://localhost:8000, which only exists on a developer's computer, so
 * every phone says "Cannot reach the server" (the 7 December staging outage).
 * A real build therefore stops here instead of going live broken.
 *   - missing            -> stop: set VITE_API_BASE_URL (Vercel project settings,
 *                           .env.production, or the build scripts, which use /api/v1)
 *   - points at localhost -> stop, unless the build is for this computer only
 *                           (GB_LOCAL_BUILD=1, used by the browser tests)
 *   - anything else      -> must be /path (same address as the screens) or https://
 */
function apiAddress(command: string, mode: string): string {
  const value = (loadEnv(mode, __dirname, 'VITE_').VITE_API_BASE_URL ?? '').trim()
  if (command !== 'build') return value || '/api/v1'
  const stop = (why: string) => {
    throw new Error(`\n\n  The screens were NOT built: ${why}\n` +
      `  Set VITE_API_BASE_URL. Normally /api/v1 (Vercel relay, or the restaurant computer).\n` +
      `  Vercel: Project > Settings > Environment Variables. Locally: frontend/.env.production.\n`)
  }
  if (!value) stop('VITE_API_BASE_URL is missing, so phones would try to reach localhost.')
  if (/\/\/(localhost|127\.0\.0\.1|\[::1\])/i.test(value) && process.env.GB_LOCAL_BUILD !== '1')
    stop(`VITE_API_BASE_URL is ${value}, which only works on this computer.`)
  if (!value.startsWith('/') && !value.startsWith('https://') && process.env.GB_LOCAL_BUILD !== '1')
    stop(`VITE_API_BASE_URL is ${value}; it must start with / or https://.`)
  console.log(`  Screens will talk to the server at: ${value}`)
  return value
}

export default defineConfig(({ command, mode }) => ({
  plugins: [vue(), offlineFileList(), pagePolicy(apiAddress(command, mode))],
  server: {
    port: 5173,
    strictPort: true,
  },
}))
