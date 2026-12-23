<template>
  <div class="change-password-view">
    <div class="change-password-card">
      <div class="brand">
        <img :src="'./favicon.svg'" alt="" class="logo" />
        <h1>ZigbeeHUB</h1>
      </div>
      <p class="subtitle">You must change the admin password before continuing.</p>
      <form class="change-password-form" @submit.prevent="doChange">
        <input
          type="password"
          v-model="oldPassword"
          class="password-input"
          placeholder="Current password"
          autofocus
          :disabled="loading"
        />
        <input
          type="password"
          v-model="newPassword"
          class="password-input"
          placeholder="New password (min 8 characters)"
          :disabled="loading"
        />
        <p class="error" v-if="error">{{ error }}</p>
        <button type="submit" class="btn btn-success" :disabled="loading || !oldPassword || !newPassword">
          {{ loading ? 'Saving...' : 'Change password' }}
        </button>
      </form>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ApiError } from '../api'
import { useAuthStore } from '../composables/useAuthStore'

const authStore = useAuthStore()
const oldPassword = ref('')
const newPassword = ref('')
const error = ref('')
const loading = ref(false)

async function doChange() {
  error.value = ''
  if (newPassword.value.length < 8) {
    error.value = 'New password must be at least 8 characters'
    return
  }
  loading.value = true
  try {
    await authStore.changePassword(oldPassword.value, newPassword.value)
  } catch (e: any) {
    if (e instanceof ApiError && e.status === 401) {
      // 401 here means either a wrong old password (inline error) or a dead
      // session token (back to the login screen).
      if (e.detail === 'Not authenticated') {
        await authStore.logout()
      } else {
        error.value = 'Invalid password'
      }
    } else if (e instanceof ApiError && e.status === 400) {
      error.value = e.detail || 'New password must be at least 8 characters'
    } else {
      error.value = e.message || 'Password change failed'
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.change-password-view {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
.change-password-card {
  background: rgba(255,255,255,0.05);
  border-radius: 12px;
  padding: 30px;
  width: 100%;
  max-width: 360px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.brand { display: flex; align-items: center; gap: 12px; justify-content: center; }
.brand .logo { width: 36px; height: 36px; }
.brand h1 { font-size: 1.4rem; color: #fff; }
.subtitle { text-align: center; color: #888; font-size: 0.9rem; }
.change-password-form { display: flex; flex-direction: column; gap: 12px; }
.password-input {
  padding: 10px 12px;
  border-radius: 6px;
  border: none;
  background: rgba(255,255,255,0.1);
  color: white;
  font-size: 14px;
}
.password-input::placeholder { color: rgba(255,255,255,0.4); }
.error { color: #ff4444; font-size: 0.85rem; }
.btn {
  padding: 10px 16px;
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
.btn-success { background: #00ff88; color: #111; }
.btn-success:hover:not(:disabled) { background: #00cc6a; }
</style>