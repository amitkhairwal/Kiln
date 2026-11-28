import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// In development the API is on :8000. Proxying it under /api means the browser only ever talks
// to one origin, the same as in production behind nginx, so there is no CORS to configure.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: 'http://localhost:8000', ws: true, rewrite: (path) => path.replace(/^\/api/, '') },
    },
  },
  test: { environment: 'jsdom', globals: false },
})
