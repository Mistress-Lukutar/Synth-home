<template>
  <div class="settings">
    <!-- 1. Connection -->
    <ConnectionPanel />

    <!-- 2. Hub -->
    <div class="control-panel">
      <div class="panel-header">
        <h2 class="panel-title">Hub</h2>
        <button class="btn btn-secondary btn-small" @click="doPermitJoin" :disabled="!hubInfo?.connected">Permit Join</button>
      </div>
      <div class="info-grid">
        <div class="info-item">
          <div class="info-label">Broker</div>
          <div class="info-value">{{ hubInfo?.broker ?? '-' }} · {{ hubInfo?.connected ? 'connected' : 'disconnected' }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Devices</div>
          <div class="info-value">{{ store.state.devices.length }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Permit Join</div>
          <div class="info-value">{{ hubInfo?.permit_join ? 'Open' : 'Closed' }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Zigbee Channel</div>
          <div class="info-value">{{ hubInfo?.channel ?? '-' }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Zigbee2MQTT</div>
          <div class="info-value">{{ hubInfo?.z2m_version ?? '-' }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Coordinator</div>
          <div class="info-value">{{ coordinatorLabel }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Uptime</div>
          <div class="info-value">{{ fmtUptime(hubInfo?.uptime_s) }}</div>
        </div>
      </div>
    </div>

    <!-- 2.5 Transitions & Liveness -->
    <div class="control-panel">
      <div class="panel-header">
        <h2 class="panel-title">Transitions &amp; Liveness</h2>
      </div>
      <p class="panel-hint">
        Transition time (seconds) for color/temperature/brightness commands
        (0 disables smoothing). Offline detection: mains devices that send no
        reports for this many minutes get pinged; a failed ping marks them
        offline.
      </p>
      <div v-if="settingsError" class="form-error">{{ settingsError }}</div>
      <div v-if="settingsSaved" class="form-success">Saved</div>
      <div class="import-row">
        <label>Transition (s)</label>
        <input
          v-model.number="transitionInput"
          type="number"
          step="0.1"
          min="0"
          max="10"
          class="form-input"
        />
        <label>Offline timeout (min)</label>
        <input
          v-model.number="availabilityInput"
          type="number"
          step="1"
          min="1"
          max="1440"
          class="form-input"
        />
        <button class="btn btn-secondary btn-small" @click="saveTransition">Save</button>
      </div>
    </div>


    <!-- 4. Custom Widgets -->
    <div class="control-panel">
      <h2 class="panel-title">Custom Widgets</h2>
      <p class="panel-hint">
        Import a widget package (.zip with a manifest and design module). Installed
        widgets appear as “Custom” nodes in the graph editor and render on dashboard
        panels.
      </p>
      <div v-if="widgetError" class="form-error">{{ widgetError }}</div>
      <div v-if="widgetSuccess" class="form-success">{{ widgetSuccess }}</div>

      <div class="import-row">
        <input
          type="file"
          accept=".zip,application/zip"
          class="file-input"
          ref="widgetFileInput"
          @change="onWidgetFilePicked"
        />
        <button class="btn btn-secondary btn-small" :disabled="!widgetFile || widgetBusy" @click="doImportWidget">
          {{ widgetBusy ? 'Working…' : 'Import widget' }}
        </button>
      </div>

      <div v-if="widgets.length" class="widget-list">
        <div v-for="w in widgets" :key="w.id" class="widget-row">
          <div class="widget-row-info">
            <span class="widget-row-name">{{ w.name }}</span>
            <span class="widget-row-meta">v{{ w.version }} · {{ w.node_type }}</span>
            <span v-if="w.description" class="widget-row-desc">{{ w.description }}</span>
          </div>
          <button class="btn btn-small btn-danger-ghost" :disabled="widgetBusy" @click="doDeleteWidget(w)">
            Remove
          </button>
        </div>
      </div>
      <p v-else class="panel-hint">No custom widgets installed.</p>
    </div>

    <!-- 5. Event Log -->
    <EventLog />

    <!-- 6. Change Password -->
    <div class="control-panel">
      <div class="panel-header">
        <h2 class="panel-title">Change Password</h2>
      </div>
      <form class="pw-form" @submit.prevent="doChangePassword">
        <div class="form-field">
          <label class="form-label" for="pw-current">Current password</label>
          <input
            id="pw-current"
            v-model="oldPassword"
            type="password"
            class="form-input"
            autocomplete="current-password"
          />
        </div>
        <div class="form-field">
          <label class="form-label" for="pw-new">New password</label>
          <input
            id="pw-new"
            v-model="newPassword"
            type="password"
            class="form-input"
            autocomplete="new-password"
          />
        </div>
        <div class="form-field">
          <label class="form-label" for="pw-confirm">Confirm new password</label>
          <input
            id="pw-confirm"
            v-model="confirmPassword"
            type="password"
            class="form-input"
            autocomplete="new-password"
          />
        </div>
        <p v-if="pwError" class="form-error">{{ pwError }}</p>
        <p v-if="pwSuccess" class="form-success">{{ pwSuccess }}</p>
        <div>
          <button type="submit" class="btn btn-secondary" :disabled="pwLoading">
            {{ pwLoading ? 'Changing...' : 'Change password' }}
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useHubStore } from '../composables/useHubStore'
import * as api from '../api'
import type { CustomWidgetManifest } from '../api'
import ConnectionPanel from './ConnectionPanel.vue'
import EventLog from './EventLog.vue'

const store = useHubStore()

async function doPermitJoin() {
  if (!hubInfo.value?.connected) return
  store.logEvent('Permit join sent (180s)')
  try {
    await api.permitJoin(180)
    loadHubInfo()
  } catch (e: any) {
    store.logEvent('Permit join error: ' + e.message)
  }
}

/* ---- Hub info panel ---- */
const hubInfo = ref<api.HubInfo | null>(null)
let hubTimer: ReturnType<typeof setInterval> | null = null

const coordinatorLabel = computed(() => {
  const i = hubInfo.value
  if (!i?.coordinator_revision) return '-'
  return `esp-coordinator v${i.coordinator_revision} (${i.coordinator_type ?? 'zboss'})`
})

function fmtUptime(s: number | null | undefined): string {
  if (s == null) return '-'
  const d = Math.floor(s / 86400)
  const h = Math.floor((s % 86400) / 3600)
  const m = Math.floor((s % 3600) / 60)
  return d ? `${d}d ${h}h ${m}m` : h ? `${h}h ${m}m` : `${m}m`
}

async function loadHubInfo() {
  try {
    hubInfo.value = await api.getHubInfo()
  } catch {
    /* keep last snapshot; panel stays readable */
  }
}

onMounted(() => {
  loadHubInfo()
  hubTimer = setInterval(loadHubInfo, 30000)
})

onUnmounted(() => {
  if (hubTimer) clearInterval(hubTimer)
})

/* ---- Transitions & liveness defaults ---- */
const transitionInput = ref(0.5)
const availabilityInput = ref(1)
const settingsError = ref('')
const settingsSaved = ref(false)

async function loadTransition() {
  try {
    const s = await api.getSettings()
    transitionInput.value = s.transition_seconds
    availabilityInput.value = s.availability_timeout_min
  } catch (e: any) {
    settingsError.value = 'Failed to load settings: ' + (e.detail || e.message)
  }
}

async function saveTransition() {
  settingsError.value = ''
  settingsSaved.value = false
  try {
    const s = await api.saveSettings({
      transition_seconds: Number(transitionInput.value),
      availability_timeout_min: Number(availabilityInput.value),
    })
    transitionInput.value = s.transition_seconds
    availabilityInput.value = s.availability_timeout_min
    settingsSaved.value = true
    setTimeout(() => (settingsSaved.value = false), 2000)
  } catch (e: any) {
    settingsError.value = 'Failed to save settings: ' + (e.detail || e.message)
  }
}

onMounted(loadTransition)

/* ---- Custom widgets ---- */
const widgets = ref<CustomWidgetManifest[]>([])
const widgetFile = ref<File | null>(null)
const widgetFileInput = ref<HTMLInputElement | null>(null)
const widgetBusy = ref(false)
const widgetError = ref('')
const widgetSuccess = ref('')

async function loadWidgets() {
  try {
    widgets.value = await api.listCustomWidgets()
  } catch (e: any) {
    widgetError.value = 'Failed to load widgets: ' + (e.detail || e.message)
  }
}

function onWidgetFilePicked(e: Event) {
  const input = e.target as HTMLInputElement
  widgetFile.value = input.files && input.files[0] ? input.files[0] : null
  widgetError.value = ''
  widgetSuccess.value = ''
}

async function doImportWidget() {
  const file = widgetFile.value
  if (!file) return
  widgetBusy.value = true
  widgetError.value = ''
  widgetSuccess.value = ''
  try {
    const installed = await api.importCustomWidget(file)
    widgetSuccess.value = `Installed “${installed.name}” v${installed.version}`
    widgetFile.value = null
    if (widgetFileInput.value) widgetFileInput.value.value = ''
    await loadWidgets()
  } catch (e: any) {
    widgetError.value = 'Import failed: ' + (e.detail || e.message)
  } finally {
    widgetBusy.value = false
  }
}

async function doDeleteWidget(w: CustomWidgetManifest) {
  if (!confirm(`Remove widget “${w.name}”? Nodes using it will stop rendering.`)) return
  widgetBusy.value = true
  widgetError.value = ''
  widgetSuccess.value = ''
  try {
    await api.deleteCustomWidget(w.id)
    widgetSuccess.value = `Removed “${w.name}”`
    await loadWidgets()
  } catch (e: any) {
    widgetError.value = 'Remove failed: ' + (e.detail || e.message)
  } finally {
    widgetBusy.value = false
  }
}

onMounted(loadWidgets)
// Reload the list whenever the backend reports an import/delete elsewhere.
watch(() => store.state.widgetsTick, () => void loadWidgets())

const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const pwError = ref('')
const pwSuccess = ref('')
const pwLoading = ref(false)

async function doChangePassword() {
  pwError.value = ''
  pwSuccess.value = ''
  if (!newPassword.value) {
    pwError.value = 'New password is required'
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    pwError.value = 'New passwords do not match'
    return
  }
  pwLoading.value = true
  try {
    await api.changePassword(oldPassword.value, newPassword.value)
    pwSuccess.value = 'Password changed'
    oldPassword.value = ''
    newPassword.value = ''
    confirmPassword.value = ''
  } catch (e: any) {
    pwError.value =
      e instanceof api.ApiError ? e.detail || e.message : e.message || 'Password change failed'
  } finally {
    pwLoading.value = false
  }
}
</script>

<style scoped>
.settings {
  max-width: 1000px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

/* ConnectionPanel carries its own 20px bottom margin from the old App.vue
 * layout; here the column gap handles the spacing instead. */
.settings :deep(.connection-panel) {
  margin-bottom: 0 !important;
}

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
  margin-bottom: 15px;
}
.panel-header .panel-title { margin-bottom: 0; }

.info-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
}
.info-item {
  background: rgba(0,0,0,0.2);
  padding: 12px;
  border-radius: 8px;
}
.info-label {
  font-size: 0.65rem;
  text-transform: uppercase;
  color: #888;
  margin-bottom: 4px;
  letter-spacing: 0.5px;
}
.info-value {
  font-size: 0.95rem;
  font-weight: 600;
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
.btn-small {
  padding: 5px 10px;
  font-size: 11px;
}
.btn-secondary {
  background: rgba(255,255,255,0.1);
  color: white;
}
.btn-secondary:hover:not(:disabled) { background: rgba(255,255,255,0.15); }

/* Custom widgets */
.panel-hint {
  color: #888;
  font-size: 0.8rem;
  margin-bottom: 12px;
  line-height: 1.4;
}
.import-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.file-input {
  color: #ccc;
  font-size: 0.8rem;
}
.file-input::file-selector-button {
  background: rgba(255, 255, 255, 0.1);
  border: none;
  border-radius: 6px;
  color: #fff;
  padding: 6px 12px;
  margin-right: 10px;
  cursor: pointer;
  font-size: 0.8rem;
}
.file-input::file-selector-button:hover {
  background: rgba(255, 255, 255, 0.15);
}
.widget-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.widget-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: rgba(0, 0, 0, 0.2);
  border-radius: 8px;
  padding: 10px 12px;
}
.widget-row-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.widget-row-name {
  color: #fff;
  font-weight: 600;
  font-size: 0.9rem;
}
.widget-row-meta {
  color: #ff77aa;
  font-size: 0.72rem;
  font-family: monospace;
}
.widget-row-desc {
  color: #888;
  font-size: 0.78rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.btn-danger-ghost {
  background: transparent;
  border: 1px solid rgba(255, 68, 68, 0.5);
  color: #ff6666;
}
.btn-danger-ghost:hover:not(:disabled) {
  background: rgba(255, 68, 68, 0.12);
}

/* Change password form */
.pw-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 480px;
}
.form-label {
  display: block;
  font-size: 0.65rem;
  text-transform: uppercase;
  color: #888;
  letter-spacing: 0.5px;
  margin-bottom: 4px;
}
.form-input {
  width: 100%;
  background: rgba(0,0,0,0.3);
  border: 1px solid rgba(255,255,255,0.15);
  border-radius: 6px;
  color: #fff;
  padding: 8px 10px;
  font-size: 13px;
  font-family: inherit;
  outline: none;
  transition: border-color 0.2s;
}
.form-input:focus { border-color: #00ff88; }
.form-error { color: #ff4444; font-size: 0.85rem; }
.form-success { color: #00ff88; font-size: 0.85rem; }

@media (max-width: 768px) {
  .info-grid { grid-template-columns: 1fr; }
}
</style>