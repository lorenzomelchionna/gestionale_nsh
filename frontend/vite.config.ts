import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'
import { readFileSync } from 'fs'

// La versione arriva da package.json, che `scripts/release.py` aggiorna a
// ogni rilascio: così il numero a piè di pagina è quello del build, non uno
// scritto a mano in un componente e dimenticato lì.
const { version } = JSON.parse(readFileSync(path.resolve(__dirname, 'package.json'), 'utf-8'))

export default defineConfig({
  plugins: [
    react(),
    // `/versione.json`: la versione di questo build, che il gestionale aperto
    // rilegge per accorgersi di un rilascio (`AvvisoVersione.tsx`). Scritto
    // nel build e non in `public/`, così non può restare indietro.
    {
      name: 'versione-json',
      apply: 'build',
      generateBundle() {
        this.emitFile({
          type: 'asset',
          fileName: 'versione.json',
          source: JSON.stringify({ versione: version }),
        })
      },
    },
  ],
  define: {
    __APP_VERSION__: JSON.stringify(version),
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: process.env.PORT ? parseInt(process.env.PORT) : 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  // `vite preview` serves the production build, which is the only way to check
  // behaviour without HMR in the way. It needs the same proxy as dev, or every
  // API call 404s against the static server.
  preview: {
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
