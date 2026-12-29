const API_BASE = '.'

/* ---- Auth token handling ---- */

const TOKEN_KEY = 'zb_auth_token'

export class ApiError extends Error {
  status: number
  detail?: string
  constructor(status: number, message: string, detail?: string) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

export function getAuthToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setAuthToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

/* Central 401 interceptor: registered handlers (the auth store) clear the
 * session and switch the app to the login view. No per-component handling. */
type UnauthorizedHandler = () => void
const unauthorizedHandlers: UnauthorizedHandler[] = []

export function onUnauthorized(fn: UnauthorizedHandler) {
  unauthorizedHandlers.push(fn)
}

function handleUnauthorized() {
  setAuthToken(null)
  for (const fn of unauthorizedHandlers) fn()
}

async function api<T>(path: string, opts?: RequestInit): Promise<T> {
  const isLogin = path === '/api/auth/login'
  // Login and change-password forms surface their own errors inline, so a 401
  // there (wrong password) must not tear down the session.
  const showsOwnErrors = isLogin || path === '/api/auth/change_password'
  const token = getAuthToken()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((opts?.headers as any) || {}),
  }
  if (token && !isLogin) headers['Authorization'] = `Bearer ${token}`
  const res = await fetch(`${API_BASE}${path}`, { headers, ...opts })
  if (!res.ok) {
    let detail: string | undefined
    try {
      detail = (await res.json())?.detail
    } catch {}
    if (res.status === 401 && !showsOwnErrors) handleUnauthorized()
    throw new ApiError(res.status, `${res.status}: ${res.statusText}`, detail)
  }
  return res.json()
}

// Auth
export const login = (password: string) =>
  api<{ token: string; username: string; must_change_password: boolean }>('/api/auth/login', { method: 'POST', body: JSON.stringify({ password }) })
export const getMe = () => api<{ username: string; must_change_password: boolean }>('/api/auth/me')
export const changePassword = (oldPassword: string, newPassword: string) =>
  api<{ ok: boolean }>('/api/auth/change_password', { method: 'POST', body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }) })
export const logout = () => api<{ ok: boolean }>('/api/auth/logout', { method: 'POST' })

export const getStatus = () => api<{ connected: boolean; port: string | null }>('/api/status')
export const listDevices = () => api<{ success: boolean; devices: any[] }>('/api/devices')
export const refreshDevices = () => api<{ success: boolean; devices: any[] }>('/api/devices/refresh', { method: 'POST' })
export const sendCommand = (ieee: string, action: string, endpoint?: number, params?: object) =>
  api<{correlation_id: string; status: string}>(`/api/devices/${ieee}/command`, {
    method: 'POST',
    body: JSON.stringify({ action, endpoint, params })
  })

export const sendColorCt = (ieee: string, ct: number, endpoint?: number) =>
  api<{correlation_id: string; status: string}>(`/api/devices/${ieee}/command`, {
    method: 'POST',
    body: JSON.stringify({ action: 'color_ct', endpoint, params: { ct } })
  })

export const sendColor = (ieee: string, hex: string, mode: 'hs' | 'xy', endpoint?: number) =>
  api<{correlation_id: string; status: string}>(`/api/devices/${ieee}/command`, {
    method: 'POST',
    body: JSON.stringify({ action: 'color', endpoint, params: { hex, mode } })
  })
export const renameDevice = (ieee: string, name: string) => api<any>(`/api/devices/${ieee}/rename`, { method: 'PATCH', body: JSON.stringify({ name }) })
export const deleteDevice = (ieee: string) => api<any>(`/api/devices/${ieee}`, { method: 'DELETE' })
export interface HubInfo {
  connected: boolean
  broker: string | null
  z2m_version: string | null
  coordinator_revision: string | null
  coordinator_type: string | null
  permit_join: boolean
  channel: number | null
  uptime_s: number | null
}
export const getHubInfo = () => api<HubInfo>('/api/hub')

// Coordinator host resource stats (live monitor in Settings)
export interface HubStats {
  cpu_percent: number | null
  load_avg: number[] | null
  cores: number | null
  ram_total_mb: number | null
  ram_used_mb: number | null
  ram_available_mb: number | null
  disk_total_mb: number | null
  disk_used_mb: number | null
  disk_free_mb: number | null
  temps: { name: string; c: number }[]
  uptime_s: number | null
}
export const getHubStats = () => api<HubStats>('/api/hub/stats')

// Logs (backend application log capture, mirrors the host journal)
export interface LogRecord {
  ts: number
  level: string
  logger: string
  msg: string
  exc?: string
}
export const getLogs = (limit = 500) =>
  api<{ success: boolean; logs: LogRecord[] }>(`/api/logs?limit=${limit}`)

export interface LogSettings {
  root_level: string
  node_default_level: string
  logger_levels: Record<string, string>
}
export interface WebUiSettings {
  transition_seconds: number
  availability_timeout_min: number
  log_settings: LogSettings
}
export const getSettings = () => api<WebUiSettings>('/api/settings')
export const saveSettings = (s: Partial<WebUiSettings>) =>
  api<WebUiSettings>('/api/settings', { method: 'PUT', body: JSON.stringify(s) })
export const getDeviceHistory = (ieee: string, key: string, windowS = 3600) =>
  api<{ ieee: string; key: string; window_s: number; points: [number, number][] }>(
    `/api/devices/${ieee}/history?key=${encodeURIComponent(key)}&window_s=${windowS}`)
export const readAttr = (ieee: string, endpoint: number | undefined, cluster: string, attribute: string) =>
  api<{correlation_id: string; status: string}>(`/api/devices/${ieee}/read-attr`, {
    method: 'POST',
    body: JSON.stringify({ endpoint, cluster, attribute })
  })

export const readAttrBatch = (items: { ieee: string; endpoint?: number; cluster: string; attribute: string; attributes?: string[] }[]) =>
  api<{correlation_id: string; status: string}[]>('/api/devices/read-attr-batch', {
    method: 'POST',
    body: JSON.stringify(items)
  })
export const permitJoin = (duration: number) => api<any>('/api/network/permit-join', { method: 'POST', body: JSON.stringify({ duration }) })

// API keys (encrypted secrets for network commands; values are write-only)
export interface ApiKeyInfo {
  name: string
  description?: string | null
  updated_at?: string | null
}
export const listApiKeys = () => api<ApiKeyInfo[]>('/api/api_keys')
export const createApiKey = (p: { name: string; value: string; description?: string | null }) =>
  api<ApiKeyInfo>('/api/api_keys', { method: 'POST', body: JSON.stringify(p) })
export const updateApiKey = (name: string, p: { value?: string; description?: string | null }) =>
  api<ApiKeyInfo>(`/api/api_keys/${encodeURIComponent(name)}`, { method: 'PUT', body: JSON.stringify(p) })
export const deleteApiKey = (name: string) =>
  api<{ success: boolean }>(`/api/api_keys/${encodeURIComponent(name)}`, { method: 'DELETE' })

// Panels
export const listPanels = () => api<any[]>('/api/panels')
export const createPanel = (payload: any) => api<any>('/api/panels', { method: 'POST', body: JSON.stringify(payload) })
export const updatePanel = (id: number, payload: any) => api<any>(`/api/panels/${id}`, { method: 'PATCH', body: JSON.stringify(payload) })
export const deletePanel = (id: number) => api<any>(`/api/panels/${id}`, { method: 'DELETE' })
export const reorderPanels = (items: { id: number; sort_order: number }[]) => api<any>('/api/panels/reorder', { method: 'PATCH', body: JSON.stringify(items) })
export const exportPanel = (id: number) => api<any>(`/api/panels/${id}/export`)

// Graphs
export const getGraph = (panelId: number) => api<any>(`/api/graphs/${panelId}`)
export const saveGraph = (panelId: number, graph: any) => api<any>(`/api/graphs/${panelId}`, { method: 'PUT', body: JSON.stringify(graph) })
export const validateGraph = (panelId: number, graph: any) => api<any>(`/api/graphs/${panelId}/validate`, { method: 'POST', body: JSON.stringify(graph) })

// Node Registry
export const getNodeRegistry = () => api<Record<string, any[]>>('/api/nodes/registry')

// Panel runtime
export const setPanelInput = (panelId: number, nodeId: string, value: any) =>
  api<any>(`/api/panels/${panelId}/input`, { method: 'POST', body: JSON.stringify({ node_id: nodeId, value }) })
export const getPanelState = (panelId: number) => api<any>(`/api/panels/${panelId}/state`)

// Custom widgets
export interface CustomWidgetManifest {
  id: string
  name: string
  version: string
  author: string
  description: string
  entry: string
  entry_mtime: number
  node_type: string
  node_label: string
  node_description: string
  default_size: { w: number; h: number }
  inputs: { name: string; label: string; type: string }[]
  outputs: { name: string; label: string; type: string }[]
  params: Record<string, any>[]
}
// Groups
export interface GroupInfo {
  id: number
  name: string
  address: number
  description?: string | null
  members: string[]
  sync?: { synced: string[]; failed: Record<string, string> }
}
export const listGroups = () => api<GroupInfo[]>('/api/groups')
export const createGroup = (payload: { name: string; address?: number | null; description?: string | null; members?: string[] }) =>
  api<GroupInfo>('/api/groups', { method: 'POST', body: JSON.stringify(payload) })
export const updateGroup = (id: number, payload: { name?: string; address?: number | null; description?: string | null; members?: string[] }) =>
  api<GroupInfo>(`/api/groups/${id}`, { method: 'PATCH', body: JSON.stringify(payload) })
export const deleteGroup = (id: number) => api<{ success: boolean }>(`/api/groups/${id}`, { method: 'DELETE' })

export const listCustomWidgets = () => api<CustomWidgetManifest[]>('/api/custom_widgets')
export const deleteCustomWidget = (id: string) =>
  api<{ success: boolean }>(`/api/custom_widgets/${encodeURIComponent(id)}`, { method: 'DELETE' })

/** Upload a widget package (.zip) and install it. Returns the installed manifest. */
export async function importCustomWidget(file: File): Promise<CustomWidgetManifest> {
  const form = new FormData()
  form.append('file', file)
  const token = getAuthToken()
  const headers: Record<string, string> = {}
  if (token) headers['Authorization'] = `Bearer ${token}`
  // No Content-Type: the browser sets the multipart boundary itself.
  const res = await fetch(`${API_BASE}/api/custom_widgets/import`, { method: 'POST', headers, body: form })
  if (!res.ok) {
    let detail: string | undefined
    try { detail = (await res.json())?.detail } catch {}
    if (res.status === 401) handleUnauthorized()
    throw new ApiError(res.status, `${res.status}: ${res.statusText}`, detail)
  }
  return res.json()
}

/**
 * URL of a widget's design module for dynamic import(). The auth token rides
 * as a query param (import() cannot set headers); `v` busts the browser module
 * cache when the package is re-imported.
 *
 * Resolved to an absolute URL against document.baseURI: a bare `import()`
 * resolves relative specifiers against the *module* URL (…/assets/…), not the
 * page, so a './api/…' path would 404. An absolute URL avoids that.
 */
export function customWidgetModuleUrl(w: { id: string; entry: string; entry_mtime: number }): string {
  const token = encodeURIComponent(getAuthToken() || '')
  const rel = `api/custom_widgets/${encodeURIComponent(w.id)}/files/${w.entry}?token=${token}&v=${w.entry_mtime}`
  return new URL(rel, document.baseURI).href
}
