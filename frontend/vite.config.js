import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    // Fejlesztés közben az /api hívásokat a FastAPI backend kapja
    proxy: {
      '/api': process.env.API_URL || 'http://localhost:8000',
    },
  },
})
