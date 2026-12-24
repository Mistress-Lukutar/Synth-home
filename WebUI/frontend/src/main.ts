import * as Vue from 'vue'
import { createApp } from 'vue'
import App from './App.vue'

/* Expose the Vue runtime to custom widget design modules.
 *
 * Design modules are plain ES modules fetched at runtime (dynamic import), so
 * they cannot resolve a bare 'vue' specifier. Anything a module needs from
 * Vue is handed to it through this global. The full Vue build (aliased in
 * vite.config.ts) compiles `template` strings, so a module only needs to
 * default-export a component options object. */
;(globalThis as any).__zigbeehubWidgetSdk = {
  ...Vue,
  createApp: undefined, // widgets must not create their own app roots
}

createApp(App).mount('#app')