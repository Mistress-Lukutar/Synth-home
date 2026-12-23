<template>
  <div class="login-view">
    <div class="login-card">
      <div class="brand">
        <img :src="'./favicon.svg'" alt="" class="logo" />
        <h1>ZigbeeHUB</h1>
      </div>
      <p class="subtitle">Signed in as <strong>admin</strong></p>
      <form class="login-form" @submit.prevent="doLogin">
        <input
          type="password"
          v-model="password"
          class="password-input"
          placeholder="Password"
          autofocus
          :disabled="loading"
        />
        <p class="error" v-if="error">{{ error }}</p>
        <button type="submit" class="btn btn-success" :disabled="loading || !password">
          {{ loading ? 'Signing in...' : 'Sign in' }}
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
const password = ref('')
const error = ref('')
const loading = ref(false)

async function doLogin() {
  error.value = ''
  loading.value = true
  try {
    await authStore.login(password.value)
    password.value = ''
  } catch (e: any) {
    if (e instanceof ApiError && e.status === 401) {
      error.value = 'Invalid password'
    } else if (e instanceof ApiError && e.status === 429) {
      error.value = e.detail || 'Too many attempts, try again later'
    } else {
      error.value = e.message || 'Login failed'
    }
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-view {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
.login-card {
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
.subtitle strong { color: #fff; }
.login-form { display: flex; flex-direction: column; gap: 12px; }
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