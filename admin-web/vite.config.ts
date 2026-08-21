import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  base: './',
  plugins: [react()],
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
  server: {
    proxy: {
      '/user-api': 'http://localhost:8000',
      '/admin-api': 'http://localhost:8000',
      '/health': 'http://localhost:8000',
    },
  },
})
