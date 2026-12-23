import { reactive, readonly } from 'vue'
import * as api from '../api'
import { useHubStore } from './useHubStore'

interface State {
  token: string | null
  username: string | null
  mustChangePassword: boolean
  authenticated: boolean
}

const state = reactive<State>({
  token: null,
  username: null,
  mustChangePassword: false,
  authenticated: false,
})

/* Clear the session. Also invoked by the central 401 interceptor in api.ts,
 * so any rejected request switches the app to the login view without any
 * per-component handling. */
function clearSession() {
  state.token = null
  state.username = null
  state.mustChangePassword = false
  state.authenticated = false
  useHubStore().stopSSE()
}

api.onUnauthorized(clearSession)

async function login(password: string) {
  const data = await api.login(password)
  api.setAuthToken(data.token)
  state.token = data.token
  state.username = data.username
  state.mustChangePassword = data.must_change_password
  state.authenticated = true
}

async function logout() {
  try {
    await api.logout()
  } catch {}
  clearSession()
}

/* Called on app mount: validate the stored token against /api/auth/me.
 * On failure (including a 401, which already cleared the token centrally)
 * the app stays unauthenticated. */
async function restore() {
  const token = api.getAuthToken()
  if (!token) {
    state.authenticated = false
    return
  }
  try {
    const me = await api.getMe()
    state.token = token
    state.username = me.username
    state.mustChangePassword = me.must_change_password
    state.authenticated = true
  } catch {
    clearSession()
  }
}

async function changePassword(oldPassword: string, newPassword: string) {
  await api.changePassword(oldPassword, newPassword)
  state.mustChangePassword = false
}

export function useAuthStore() {
  return {
    state: readonly(state),
    login,
    logout,
    restore,
    changePassword,
  }
}