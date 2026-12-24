<template>
  <div class="control-panel">
    <div class="panel-header">
      <h2 class="panel-title">Devices</h2>
      <button class="btn btn-secondary btn-small" @click="onRefresh" :disabled="!store.state.isConnected">Refresh</button>
    </div>
    <div class="device-cards-container">
      <div v-if="store.state.devices.length === 0" class="device-empty">
        {{ store.state.isConnected ? 'No devices found' : 'Not connected' }}
      </div>
      <DeviceCard v-for="d in store.state.devices" :key="d.ieee" :device="d" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { useHubStore } from '../composables/useHubStore'
import DeviceCard from './DeviceCard.vue'

const store = useHubStore()

async function onRefresh() {
  await store.refreshDevices()
  await store.pollDevices()
}
</script>

<style scoped>
.control-panel {
  background: rgba(255,255,255,0.05);
  border-radius: 12px;
  padding: 20px;
  backdrop-filter: blur(10px);
  transition: opacity 0.3s;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 15px;
  flex-shrink: 0;
}
.panel-title {
  font-size: 1rem;
  color: #aaa;
  text-transform: uppercase;
  letter-spacing: 1px;
  flex-shrink: 0;
}

/* Devices grid — up to 4 columns */
.device-cards-container {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 12px;
}
.device-empty {
  grid-column: 1 / -1;
  text-align: center;
  color: #666;
  padding: 30px;
  font-style: italic;
}

.btn {
  padding: 8px 16px;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  transition: all 0.2s;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}
.btn:disabled { opacity: 0.4; cursor: not-allowed; }
.btn-secondary {
  background: rgba(255,255,255,0.1);
  color: white;
}
.btn-secondary:hover:not(:disabled) { background: rgba(255,255,255,0.15); }
.btn-small { padding: 6px 12px; font-size: 12px; }

@media (max-width: 768px) {
  .device-cards-container { grid-template-columns: 1fr; }
}
</style>