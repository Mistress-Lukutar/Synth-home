<template>
  <div class="settings">
    <!-- 1. Connection -->
    <ConnectionPanel />

    <!-- 2. Network -->
    <div class="control-panel">
      <div class="panel-header">
        <h2 class="panel-title">Network</h2>
        <button class="btn btn-secondary btn-small" @click="doPermitJoin" :disabled="!store.state.isConnected">Permit Join</button>
      </div>
      <div class="info-grid">
        <div class="info-item">
          <div class="info-label">Network State</div>
          <div class="info-value">{{ store.state.isConnected ? 'Open' : '-' }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Joined Devices</div>
          <div class="info-value">{{ store.state.devices.length }}</div>
        </div>
      </div>
    </div>

    <!-- 3. Hub Info -->
    <div class="control-panel">
      <h2 class="panel-title">Hub Info</h2>
      <div class="info-grid">
        <div class="info-item">
          <div class="info-label">Port</div>
          <div class="info-value">{{ store.state.currentPort ?? '-' }}</div>
        </div>
        <div class="info-item">
          <div class="info-label">Uptime</div>
          <div class="info-value">-</div>
        </div>
        <div class="info-item">
          <div class="info-label">Firmware</div>
          <div class="info-value">-</div>
        </div>
        <div class="info-item">
          <div class="info-label">Zigbee Role</div>
          <div class="info-value">Coordinator</div>
        </div>
      </div>
    </div>

    <!-- 4. Event Log -->
    <EventLog />

    <!-- 5. Change Password -->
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
import { ref } from 'vue'
import { useHubStore } from '../composables/useHubStore'
import * as api from '../api'
import ConnectionPanel from './ConnectionPanel.vue'
import EventLog from './EventLog.vue'

const store = useHubStore()

async function doPermitJoin() {
  if (!store.state.isConnected) return
  store.logEvent('Permit join sent (180s)')
  try {
    await api.permitJoin(180)
  } catch (e: any) {
    store.logEvent('Permit join error: ' + e.message)
  }
}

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
.btn-secondary {
  background: rgba(255,255,255,0.1);
  color: white;
}
.btn-secondary:hover:not(:disabled) { background: rgba(255,255,255,0.15); }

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