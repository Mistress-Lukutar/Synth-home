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

export const listPorts = () => api<{ ports: string[] }>('/api/ports')
export const connectPort = (port: string) => api<{ success: boolean; error?: string; data?: any }>('/api/connect', { method: 'POST', body: JSON.stringify({ port }) })
export const disconnectPort = () => api<{ success: boolean }>('/api/disconnect', { method: 'POST' })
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
