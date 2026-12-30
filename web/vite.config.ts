import tailwindcss from '@tailwindcss/vite'
import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// Dev mode (PHASE7_SPEC Section 6): the root .env is the ONE config file. It
// is read here, in Node — the token never enters the browser bundle; the dev
// proxy adds the Authorization header server-side exactly like nginx does in
// prod. Dev and prod differ only in who serves the JavaScript.
export default defineConfig(({ mode }) => {
  const repoRoot = fileURLToPath(new URL('..', import.meta.url))
  const env = loadEnv(mode, repoRoot, 'ATLAS_')
  return {
    plugins: [react(), tailwindcss()],
    server: {
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: true,
          configure: (proxy) => {
            proxy.on('proxyReq', (proxyReq) => {
              proxyReq.setHeader('Authorization', `Bearer ${env.ATLAS_API_TOKEN ?? ''}`)
            })
          },
        },
      },
    },
  }
})
