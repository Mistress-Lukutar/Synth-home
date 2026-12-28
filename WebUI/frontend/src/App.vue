<template>
  <!-- Auth gating: no main UI (and no SSE) until authenticated. -->
  <LoginView v-if="!authStore.state.authenticated" />
  <ChangePasswordView v-else-if="authStore.state.mustChangePassword" />
  <div class="container" v-else>
    <header>
      <div class="brand">
        <img :src="'./favicon.svg'" alt="" class="logo" />
        <div>
          <h1>ZigbeeHUB</h1>
          <p>Zigbee2MQTT Coordinator</p>
        </div>
      </div>
      <div class="header-right">
        <nav class="tab-nav">
          <button
            v-for="t in tabs"
            :key="t.name"
            class="tab-btn"
            :class="{ active: route === t.name }"
            @click="navigate(t.name)"
          >{{ t.label }}</button>
        </nav>
        <div class="conn-chip" :class="{ connected: store.state.isConnected }">
          <span class="chip-dot"></span>
          <span>{{ connectionText }}</span>
        </div>
      </div>
    </header>

    <DashboardPage v-if="route === 'dashboard'" />
    <DevicesPage v-if="route === 'devices'" />
    <SettingsPage v-if="route === 'settings'" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import DashboardPage from './components/DashboardPage.vue'
import DevicesPage from './components/DevicesPage.vue'
import SettingsPage from './components/SettingsPage.vue'
import LoginView from './components/LoginView.vue'
import ChangePasswordView from './components/ChangePasswordView.vue'
import { useHubStore } from './composables/useHubStore'
import { useAuthStore } from './composables/useAuthStore'
import { useCustomWidgets } from './composables/useCustomWidgets'
import { useHashRoute, type RouteName } from './composables/useRoute'

const store = useHubStore()
const authStore = useAuthStore()
const customWidgets = useCustomWidgets()
const { route, navigate } = useHashRoute()

const tabs: { name: RouteName; label: string }[] = [
  { name: 'dashboard', label: 'Dashboard' },
  { name: 'devices', label: 'Devices' },
  { name: 'settings', label: 'Settings' },
]

const connectionText = computed(() => {
  if (!store.state.isConnected) return 'Disconnected'
  return store.state.currentPort ? `Connected · ${store.state.currentPort}` : 'Connected'
})

onMounted(async () => {
  await authStore.restore()
  if (authStore.state.authenticated && !authStore.state.mustChangePassword) {
    store.loadPanels()
    void customWidgets.loadWidgets()
    void store.restoreConnection()
  }
})

/* Logging in (or finishing the forced password change) happens inside the
 * same mount: load panels and restore the hub connection at that point. */
watch(
  () => [authStore.state.authenticated, authStore.state.mustChangePassword],
  ([authed, mustChange]) => {
    if (authed && !mustChange) {
      store.loadPanels()
      void customWidgets.loadWidgets()
      void store.restoreConnection()
    }
  },
)

// Reload the custom widget catalogue whenever the backend reports an
// import/delete (SSE custom_widgets_changed -> widgetsTick).
watch(() => store.state.widgetsTick, () => void customWidgets.loadWidgets())
</script>

<style>
* { margin: 0; padding: 0; box-sizing: border-box; }

/* Native form controls (select popups, date/range inputs) render dark. */
:root {
  color-scheme: dark;
}

body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  background: #1a1a1a;
  min-height: 100vh;
  color: #fff;
}

/* Dark scrollbars globally */
::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}
::-webkit-scrollbar-track {
  background: rgba(0, 0, 0, 0.2);
  border-radius: 4px;
}
::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.15);
  border-radius: 4px;
}
::-webkit-scrollbar-thumb:hover {
  background: rgba(255, 255, 255, 0.25);
}
/* Firefox */
* {
  scrollbar-width: thin;
  scrollbar-color: rgba(255, 255, 255, 0.15) rgba(0, 0, 0, 0.2);
}

.container {
  max-width: 1600px;
  margin: 0 auto;
  padding: 15px 30px 30px;
  display: flex;
  flex-direction: column;
}

header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 15px 0 20px;
  border-bottom: 1px solid rgba(255,255,255,0.1);
  margin-bottom: 20px;
  flex-shrink: 0;
  /* Pinned on every page while scrolling. */
  position: sticky;
  top: 0;
  z-index: 40;
  background: #1a1a1a;
}

.brand { display: flex; align-items: center; gap: 15px; }
.brand .logo { width: 40px; height: 40px; }
h1 { font-size: 1.5rem; color: #fff; }
header p { color: #888; font-size: 0.9rem; }

@media (max-width: 768px) {
  .container { padding: 10px 15px; }
  header { flex-direction: column; text-align: center; gap: 5px; }
}
</style>

<style scoped>
.header-right {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

/* Tab navigation pills */
.tab-nav { display: flex; gap: 4px; }
.tab-btn {
  background: none;
  border: none;
  font-family: inherit;
  font-size: 0.9rem;
  color: #888;
  padding: 6px 14px;
  border-radius: 999px;
  cursor: pointer;
  transition: color 0.2s, background 0.2s;
}
.tab-btn:hover { color: #ccc; background: rgba(255,255,255,0.06); }
.tab-btn.active { color: #00ff88; background: rgba(0, 255, 136, 0.1); }

/* Connection status chip */
.conn-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  border: 1px solid rgba(255,255,255,0.15);
  border-radius: 999px;
  padding: 4px 12px;
  font-size: 0.75rem;
  color: #888;
  white-space: nowrap;
}
.chip-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #666;
  flex-shrink: 0;
}
.conn-chip.connected { color: #ccc; border-color: rgba(0, 255, 136, 0.35); }
.conn-chip.connected .chip-dot { background: #00ff88; }

@media (max-width: 768px) {
  .header-right { justify-content: center; }
}
</style>
