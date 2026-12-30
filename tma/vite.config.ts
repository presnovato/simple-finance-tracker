import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react(), {
    name: 'preload-telegram-bridge',
    transformIndexHtml(_, { bundle }) {
      for (const bridge in bundle) {
        if (/^assets\/telegram-web-app-.*\.js$/.test(bridge)) {
          return [{ tag: 'link', attrs: { rel: 'modulepreload', href: '/' + bridge } }]
        }
      }
    },
  }],
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: 'react', test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/ },
            { name: 'charts', test: /node_modules[\\/](recharts|d3-[^/\\]+|victory-vendor)[\\/]/ },
          ],
        },
      },
    },
  },
  server: {
    fs: { strict: false },
    proxy: {
      '/api': 'http://localhost:8080',
    },
  },
})
