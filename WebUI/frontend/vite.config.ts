import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

// https://vite.dev/config/
export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    alias: {
      // Full build (with the template compiler): custom widget design modules
      // are loaded at runtime and may use `template` strings, which the
      // runtime-only build cannot compile.
      vue: 'vue/dist/vue.esm-bundler.js',
    },
  },
  build: {
    outDir: resolve(__dirname, '../static/dist'),
    emptyOutDir: true,
  },
  server: {
    proxy: {
      '/api': 'http://localhost:8080',
      '/events': {
        target: 'http://localhost:8080',
        ws: false,
        changeOrigin: true,
      },
    },
  },
})
