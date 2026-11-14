import { env } from 'node:process'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: { port: 5173, strictPort: true },
  test: {
    environment: 'happy-dom',
    environmentOptions: { happyDOM: { url: env.TEST_FRONTEND_ORIGIN || 'http://localhost:5173' } },
    restoreMocks: true,
    unstubGlobals: true,
  },
})
