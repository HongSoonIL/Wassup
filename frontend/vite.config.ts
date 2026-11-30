import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwind()],
  base: './',
  build: {
    rollupOptions: {
      output: {
        entryFileNames: 'assets/chat.js',
        assetFileNames: info => {
          if (info.names.includes('wassup-wordmark.svg')) return 'assets/wassup-wordmark.svg'
          if (info.names.some(name => name.endsWith('.css'))) return 'assets/chat.css'
          return 'assets/[name]-[hash][extname]'
        },
      },
    },
  },
})
