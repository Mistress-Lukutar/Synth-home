<template>
  <div class="settings-v2">
    <div class="settings-search">
      <input
        v-model="query"
        type="text"
        placeholder="Search settings"
        class="search-input"
      />
    </div>

    <div class="settings-body">
      <!-- Sidebar: category tree with subcategories -->
      <aside class="settings-tree">
        <div v-for="cat in visibleTree" :key="cat.id" class="tree-cat">
          <button class="tree-cat-header" @click="toggleCat(cat.id)">
            <span class="chev" :class="{ open: isExpanded(cat.id) }">&#9656;</span>
            <span class="tree-cat-title">{{ cat.title }}</span>
          </button>
          <div v-if="isExpanded(cat.id)" class="tree-items">
            <button
              v-for="it in cat.items"
              :key="it.id"
              class="tree-item"
              @click="scrollToItem(it.id)"
            >
              {{ it.title }}
            </button>
          </div>
        </div>
        <p v-if="!visibleTree.length" class="tree-empty">No settings match</p>
      </aside>

      <!-- Content: sections with anchor blocks -->
      <main class="settings-main">
        <template v-for="cat in visibleTree" :key="cat.id">
          <section v-if="catVisible(cat)" class="settings-section">
            <h2 class="section-title">{{ cat.title }}</h2>

            <!-- Hub / Connection -->
            <div v-if="inCat(cat, 'hub-connection')" id="set-hub-connection" class="setting-block">
              <div class="setting-label">Connection</div>
              <div class="setting-hint">MQTT broker link to Zigbee2MQTT.</div>
              <div class="kv"><span class="k">Broker</span><span class="v">{{ hubInfo?.broker ?? '-' }} · {{ hubInfo?.connected ? 'connected' : 'disconnected' }}</span></div>
              <div class="kv"><span class="k">Permit Join</span><span class="v">{{ hubInfo?.permit_join ? 'Open' : 'Closed' }}</span></div>
              <button class="btn btn-secondary btn-small" @click="doPermitJoin" :disabled="!hubInfo?.connected">Permit Join (180s)</button>
            </div>

            <!-- Hub / Network -->
            <div v-if="inCat(cat, 'hub-network')" id="set-hub-network" class="setting-block">
              <div class="setting-label">Network</div>
              <div class="setting-hint">Zigbee network identity and size.</div>
              <div class="kv"><span class="k">Devices</span><span class="v">{{ store.state.devices.length }}</span></div>
              <div class="kv"><span class="k">Zigbee channel</span><span class="v">{{ hubInfo?.channel ?? '-' }}</span></div>
            </div>

            <!-- Hub / Software -->
            <div v-if="inCat(cat, 'hub-software')" id="set-hub-software" class="setting-block">
              <div class="setting-label">Software</div>
              <div class="setting-hint">Coordinator and bridge versions.</div>
              <div class="kv"><span class="k">Zigbee2MQTT</span><span class="v">{{ hubInfo?.z2m_version ?? '-' }}</span></div>
              <div class="kv"><span class="k">Coordinator</span><span class="v">{{ coordinatorLabel }}</span></div>
            </div>

            <!-- Hub / Uptime -->
            <div v-if="inCat(cat, 'hub-uptime')" id="set-hub-uptime" class="setting-block">
              <div class="setting-label">Uptime</div>
              <div class="setting-hint">Zigbee2MQTT process uptime.</div>
              <div class="kv"><span class="k">Uptime</span><span class="v">{{ fmtUptime(hubInfo?.uptime_s) }}</span></div>
            </div>

            <!-- Hub / Live monitor -->
            <div v-if="inCat(cat, 'hub-monitor')" id="set-hub-monitor" class="setting-block">
              <div class="setting-label">Live monitor</div>
              <div class="setting-hint">
                Coordinator host (Raspberry Pi) resource load, refreshed every 5 s.
              </div>
              <div v-if="meters.length" class="monitor">
                <div v-for="m in meters" :key="m.name" class="meter">
                  <div class="meter-head">
                    <span class="meter-name">{{ m.name }}</span>
                    <span class="meter-val">{{ m.value }}</span>
                  </div>
                  <div class="meter-track">
                    <div class="meter-fill" :class="m.tone" :style="{ width: m.pct + '%' }"></div>
                  </div>
                </div>
                <div class="monitor-sub">
                  load {{ loadLabel }} · {{ stats?.cores ?? '-' }} cores · host uptime
                  {{ fmtUptime(stats?.uptime_s) }}
                </div>
              </div>
              <p v-else class="setting-hint">No host stats available.</p>
            </div>

            <!-- Commands / Transition -->
            <div v-if="inCat(cat, 'cmd-transition')" id="set-cmd-transition" class="setting-block">
              <div class="setting-label">Transition</div>
              <div class="setting-hint">
                Transition time (seconds) for color, temperature and brightness
                commands. 0 disables smoothing.
              </div>
              <input v-model.number="transitionInput" type="number" step="0.1" min="0" max="10" class="form-input narrow" />
            </div>

            <!-- Commands / Offline detection -->
            <div v-if="inCat(cat, 'cmd-offline')" id="set-cmd-offline" class="setting-block">
              <div class="setting-label">Offline detection</div>
              <div class="setting-hint">
                Mains devices without reports for this many minutes get pinged;
                a failed ping marks them offline.
              </div>
              <input v-model.number="availabilityInput" type="number" step="1" min="1" max="1440" class="form-input narrow" />
              <div class="settings-actions">
                <button class="btn btn-secondary btn-small" @click="saveTransition">Save</button>
                <span v-if="settingsError" class="form-error">{{ settingsError }}</span>
                <span v-if="settingsSaved" class="form-success">Saved</span>
              </div>
            </div>

            <!-- Widgets / Import -->
            <div v-if="inCat(cat, 'wdg-import')" id="set-wdg-import" class="setting-block">
              <div class="setting-label">Import widget</div>
              <div class="setting-hint">
                Install a widget package (.zip with manifest and design module).
                Installed widgets appear as “Custom” nodes in the graph editor.
              </div>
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
              <div v-if="widgetError" class="form-error">{{ widgetError }}</div>
              <div v-if="widgetSuccess" class="form-success">{{ widgetSuccess }}</div>
            </div>

            <!-- Widgets / Installed -->
            <div v-if="inCat(cat, 'wdg-installed')" id="set-wdg-installed" class="setting-block">
              <div class="setting-label">Installed widgets</div>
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
              <p v-else class="setting-hint">No custom widgets installed.</p>
            </div>

            <!-- API / Keys -->
            <div v-if="inCat(cat, 'api-keys')" id="set-api-keys" class="setting-block">
              <div class="setting-label">API Keys</div>
              <div class="setting-hint">
                Secrets for network commands. Reference a key inside a curl-like
                command as <code>${NAME}</code> — values are stored
                encrypted and never displayed again.
              </div>
              <div v-if="apiKeys.length" class="widget-list">
                <div v-for="k in apiKeys" :key="k.name" class="widget-row">
                  <div class="widget-row-info">
                    <span class="widget-row-name">{{ k.name }}</span>
                    <span v-if="k.description" class="widget-row-desc">{{ k.description }}</span>
                  </div>
                  <div class="api-key-row-actions">
                    <button class="btn btn-secondary btn-small" @click="startReplaceKey(k)">
                      Replace value
                    </button>
                    <button class="btn btn-small btn-danger-ghost" :disabled="apiKeyBusy" @click="doDeleteApiKey(k)">
                      Delete
                    </button>
                  </div>
                </div>
              </div>
              <p v-else class="setting-hint">No API keys stored.</p>

              <form v-if="apiKeyReplacing" class="pw-form" @submit.prevent="doReplaceKey">
                <span class="setting-hint">New value for {{ apiKeyReplacing.name }}</span>
                <input
                  v-model="apiKeyReplaceValue"
                  type="password"
                  class="form-input narrow"
                  placeholder="New secret value"
                  autocomplete="new-password"
                />
                <div class="settings-actions">
                  <button type="submit" class="btn btn-secondary btn-small" :disabled="apiKeyBusy || !apiKeyReplaceValue">
                    {{ apiKeyBusy ? 'Saving…' : 'Save' }}
                  </button>
                  <button type="button" class="btn btn-secondary btn-small" @click="apiKeyReplacing = null">
                    Cancel
                  </button>
                </div>
              </form>

              <form class="pw-form" @submit.prevent="doCreateApiKey">
                <input
                  v-model="newApiKey.name"
                  type="text"
                  class="form-input narrow"
                  placeholder="Name (e.g. TASMOTA_KEY)"
                  spellcheck="false"
                />
                <input
                  v-model="newApiKey.value"
                  type="password"
                  class="form-input narrow"
                  placeholder="Secret value"
                  autocomplete="new-password"
                />
                <input
                  v-model="newApiKey.description"
                  type="text"
                  class="form-input narrow"
                  placeholder="Description (optional)"
                />
                <div class="settings-actions">
                  <button type="submit" class="btn btn-secondary btn-small" :disabled="apiKeyBusy">
                    {{ apiKeyBusy ? 'Adding…' : 'Add key' }}
                  </button>
                </div>
              </form>
              <p v-if="apiKeyError" class="form-error">{{ apiKeyError }}</p>
              <p v-if="apiKeySuccess" class="form-success">{{ apiKeySuccess }}</p>
            </div>

            <!-- Security / Password -->
            <div v-if="inCat(cat, 'sec-password')" id="set-sec-password" class="setting-block">
              <div class="setting-label">Password</div>
              <div class="setting-hint">Change the WebUI admin password.</div>
              <form class="pw-form" @submit.prevent="doChangePassword">
                <input v-model="oldPassword" type="password" class="form-input narrow" placeholder="Current password" autocomplete="current-password" />
                <input v-model="newPassword" type="password" class="form-input narrow" placeholder="New password" autocomplete="new-password" />
                <input v-model="confirmPassword" type="password" class="form-input narrow" placeholder="Confirm new password" autocomplete="new-password" />
                <p v-if="pwError" class="form-error">{{ pwError }}</p>
                <p v-if="pwSuccess" class="form-success">{{ pwSuccess }}</p>
                <div>
                  <button type="submit" class="btn btn-secondary btn-small" :disabled="pwLoading">
                    {{ pwLoading ? 'Changing...' : 'Change password' }}
                  </button>
                </div>
              </form>
            </div>

            <!-- Logs / Log levels -->
            <div v-if="inCat(cat, 'log-levels')" id="set-log-levels" class="setting-block">
              <div class="setting-label">Log levels</div>
              <div class="setting-hint">
                Runtime verbosity of the system loggers. “Inherit” follows the root
                level; nodes without an explicit log_level use the node default.
              </div>
              <div class="log-level-row">
                <span class="log-level-name">Root</span>
                <select v-model="logSettings.root_level" class="form-input narrow">
                  <option v-for="lv in ROOT_LEVELS" :key="lv" :value="lv">{{ lv }}</option>
                </select>
              </div>
              <div class="log-level-row">
                <span class="log-level-name">Node default</span>
                <select v-model="logSettings.node_default_level" class="form-input narrow">
                  <option value="info">info</option>
                  <option value="warning">warning</option>
                </select>
              </div>
              <div v-for="lg in LOGGER_OPTIONS" :key="lg.name" class="log-level-row">
                <span class="log-level-name">{{ lg.label }}</span>
                <select
                  v-model="logSettings.logger_levels[lg.name]"
                  class="form-input narrow"
                >
                  <option value="inherit">Inherit</option>
                  <option v-for="lv in ROOT_LEVELS" :key="lv" :value="lv">{{ lv }}</option>
                </select>
              </div>
              <div class="settings-actions">
                <button class="btn btn-secondary btn-small" @click="saveLogSettings">Save</button>
                <span v-if="settingsError" class="form-error">{{ settingsError }}</span>
                <span v-if="settingsSaved" class="form-success">Saved</span>
              </div>
            </div>

            <!-- Logs -->
            <div v-if="inCat(cat, 'log-events')" id="set-log-events" class="setting-block">
              <div class="setting-label">Application log</div>
              <div class="setting-hint">Backend service logs — the same records the host journal keeps (last 500).</div>
              <EventLog />
            </div>
          </section>
        </template>
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useHubStore } from '../composables/useHubStore'
import * as api from '../api'
import type { CustomWidgetManifest } from '../api'
import EventLog from './EventLog.vue'

const store = useHubStore()

/* ---- Sidebar tree model ---- */
interface TreeItem {
  id: string
  title: string
  haystack: string
}
interface TreeCat {
  id: string
  title: string
  items: TreeItem[]
}

const tree: TreeCat[] = [
  {
    id: 'hub',
    title: 'Hub',
    items: [
      { id: 'hub-connection', title: 'Connection', haystack: 'broker mqtt connection permit join' },
      { id: 'hub-network', title: 'Network', haystack: 'devices channel network zigbee' },
      { id: 'hub-software', title: 'Software', haystack: 'zigbee2mqtt coordinator version firmware zboss' },
      { id: 'hub-uptime', title: 'Uptime', haystack: 'uptime' },
      {
        id: 'hub-monitor',
        title: 'Live monitor',
        haystack: 'live monitor cpu ram memory disk temperature load coordinator host raspberry system',
      },
    ],
  },
  {
    id: 'commands',
    title: 'Commands',
    items: [
      { id: 'cmd-transition', title: 'Transition', haystack: 'transition color temperature brightness smoothing seconds' },
      { id: 'cmd-offline', title: 'Offline detection', haystack: 'offline timeout liveness availability ping minutes' },
    ],
  },
  {
    id: 'widgets',
    title: 'Widgets',
    items: [
      { id: 'wdg-import', title: 'Import', haystack: 'widget import zip package' },
      { id: 'wdg-installed', title: 'Installed', haystack: 'widget installed remove delete' },
    ],
  },
  {
    id: 'api',
    title: 'API',
    items: [
      { id: 'api-keys', title: 'API Keys', haystack: 'api keys secrets tokens http network commands encryption placeholders' },
    ],
  },
  {
    id: 'security',
    title: 'Security',
    items: [{ id: 'sec-password', title: 'Password', haystack: 'password change account security' }],
  },
  {
    id: 'logs',
    title: 'Logs',
    items: [
      { id: 'log-levels', title: 'Log levels', haystack: 'log levels system root logger verbosity' },
      { id: 'log-events', title: 'Application log', haystack: 'application log backend journal' },
    ],
  },
]

const query = ref('')
const expanded = ref<Set<string>>(new Set(tree.map((c) => c.id)))

function show(itemId: string): boolean {
  const q = query.value.trim().toLowerCase()
  if (!q) return true
  const item = tree.flatMap((c) => c.items).find((i) => i.id === itemId)
  return !!item && item.haystack.includes(q)
}

/* Content blocks must render only inside their own category section —
 * otherwise every category repeats the full block list (duplicates). */
function inCat(cat: TreeCat, itemId: string): boolean {
  return cat.items.some((i) => i.id === itemId)
}

const visibleTree = computed<TreeCat[]>(() =>
  tree
    .map((cat) => ({ ...cat, items: cat.items.filter((i) => show(i.id)) }))
    .filter((cat) => cat.items.length > 0),
)

function catVisible(cat: TreeCat): boolean {
  return cat.items.some((i) => show(i.id))
}

function isExpanded(catId: string): boolean {
  return query.value.trim() !== '' || expanded.value.has(catId)
}

function toggleCat(catId: string) {
  const next = new Set(expanded.value)
  if (next.has(catId)) next.delete(catId)
  else next.add(catId)
  expanded.value = next
}

function scrollToItem(itemId: string) {
  document.getElementById(`set-${itemId}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

/* ---- Hub info ---- */
async function doPermitJoin() {
  if (!hubInfo.value?.connected) return
  try {
    await api.permitJoin(180)
    loadHubInfo()
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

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

/* ---- Live monitor (coordinator host stats) ---- */
const stats = ref<api.HubStats | null>(null)
let statsTimer: ReturnType<typeof setInterval> | null = null

async function loadStats() {
  try {
    stats.value = await api.getHubStats()
  } catch {
    /* keep last snapshot; panel stays readable */
  }
}

interface Meter {
  name: string
  value: string
  pct: number
  tone: 'ok' | 'warn' | 'bad'
}

function gib(mb: number | null): string {
  return mb == null ? '-' : (mb / 1024).toFixed(1)
}

function clampPct(pct: number): number {
  return Math.max(0, Math.min(100, pct))
}

function tone(pct: number): 'ok' | 'warn' | 'bad' {
  return pct >= 90 ? 'bad' : pct >= 75 ? 'warn' : 'ok'
}

const meters = computed<Meter[]>(() => {
  const s = stats.value
  if (!s) return []
  const out: Meter[] = []
  if (s.cpu_percent != null) {
    out.push({
      name: 'CPU',
      value: `${s.cpu_percent.toFixed(0)}%`,
      pct: clampPct(s.cpu_percent),
      tone: tone(s.cpu_percent),
    })
  }
  if (s.ram_total_mb) {
    const used = s.ram_used_mb ?? 0
    const pct = (used / s.ram_total_mb) * 100
    out.push({
      name: 'RAM',
      value: `${gib(used)} / ${gib(s.ram_total_mb)} GiB`,
      pct: clampPct(pct),
      tone: tone(pct),
    })
  }
  if (s.disk_total_mb) {
    const free = s.disk_free_mb ?? 0
    const pct = (free / s.disk_total_mb) * 100
    out.push({
      name: 'Disk free',
      value: `${gib(free)} / ${gib(s.disk_total_mb)} GiB`,
      pct: clampPct(pct),
      tone: pct <= 10 ? 'bad' : pct <= 20 ? 'warn' : 'ok',
    })
  }
  const temp = s.temps && s.temps.length ? Math.max(...s.temps.map((t) => t.c)) : null
  if (temp != null) {
    out.push({
      name: 'Temperature',
      value: `${temp.toFixed(1)} °C`,
      pct: clampPct(temp),
      tone: tone(temp),
    })
  }
  return out
})

const loadLabel = computed(() =>
  stats.value?.load_avg ? stats.value.load_avg.map((v) => v.toFixed(2)).join(' / ') : '-',
)

onMounted(() => {
  loadHubInfo()
  hubTimer = setInterval(loadHubInfo, 30000)
  loadStats()
  statsTimer = setInterval(loadStats, 5000)
})

onUnmounted(() => {
  if (hubTimer) clearInterval(hubTimer)
  if (statsTimer) clearInterval(statsTimer)
})

/* ---- Commands settings ---- */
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

/* ---- Log level settings ---- */
const ROOT_LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR']
const LOGGER_OPTIONS = [
  { name: 'app.middleware.logging', label: 'HTTP requests' },
  { name: 'apscheduler.executors.default', label: 'Scheduler ticks' },
  { name: 'apscheduler.scheduler', label: 'Scheduler jobs' },
  { name: 'app.services.hub_service', label: 'Hub traffic' },
  { name: 'app.services.device_state_manager', label: 'Device state' },
]

const logSettings = ref<api.LogSettings>({
  root_level: 'INFO',
  node_default_level: 'warning',
  logger_levels: {},
})

function normalizeLogSettings(ls: api.LogSettings) {
  const levels: Record<string, string> = {}
  for (const lg of LOGGER_OPTIONS) levels[lg.name] = ls.logger_levels?.[lg.name] || 'inherit'
  logSettings.value = {
    root_level: ls.root_level || 'INFO',
    node_default_level: ls.node_default_level || 'warning',
    logger_levels: levels,
  }
}

async function loadLogSettings() {
  try {
    const s = await api.getSettings()
    normalizeLogSettings(s.log_settings)
  } catch (e: any) {
    settingsError.value = 'Failed to load settings: ' + (e.detail || e.message)
  }
}

async function saveLogSettings() {
  settingsError.value = ''
  settingsSaved.value = false
  try {
    const s = await api.saveSettings({ log_settings: logSettings.value })
    normalizeLogSettings(s.log_settings)
    settingsSaved.value = true
    setTimeout(() => (settingsSaved.value = false), 2000)
  } catch (e: any) {
    settingsError.value = 'Failed to save settings: ' + (e.detail || e.message)
  }
}

onMounted(loadLogSettings)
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

/* ---- Password ---- */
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

/* ---- API keys ---- */
const apiKeys = ref<api.ApiKeyInfo[]>([])
const apiKeyBusy = ref(false)
const apiKeyError = ref('')
const apiKeySuccess = ref('')
const newApiKey = ref({ name: '', value: '', description: '' })
const apiKeyReplacing = ref<api.ApiKeyInfo | null>(null)
const apiKeyReplaceValue = ref('')

function apiKeyFlash(msg: string) {
  apiKeySuccess.value = msg
  setTimeout(() => (apiKeySuccess.value = ''), 2000)
}

async function loadApiKeys() {
  try {
    apiKeys.value = await api.listApiKeys()
  } catch (e: any) {
    apiKeyError.value = 'Failed to load API keys: ' + (e.detail || e.message)
  }
}

async function doCreateApiKey() {
  apiKeyError.value = ''
  const name = newApiKey.value.name.trim()
  if (!name || !newApiKey.value.value) {
    apiKeyError.value = 'Name and value are required'
    return
  }
  apiKeyBusy.value = true
  try {
    await api.createApiKey({
      name,
      value: newApiKey.value.value,
      description: newApiKey.value.description.trim() || null,
    })
    newApiKey.value = { name: '', value: '', description: '' }
    apiKeyFlash(`Added "${name}"`)
    await loadApiKeys()
  } catch (e: any) {
    apiKeyError.value = 'Add failed: ' + (e.detail || e.message)
  } finally {
    apiKeyBusy.value = false
  }
}

async function doDeleteApiKey(k: api.ApiKeyInfo) {
  if (!confirm(`Delete API key "${k.name}"?`)) return
  apiKeyBusy.value = true
  apiKeyError.value = ''
  try {
    await api.deleteApiKey(k.name)
    apiKeyFlash(`Removed "${k.name}"`)
    await loadApiKeys()
  } catch (e: any) {
    apiKeyError.value = 'Delete failed: ' + (e.detail || e.message)
  } finally {
    apiKeyBusy.value = false
  }
}

function startReplaceKey(k: api.ApiKeyInfo) {
  apiKeyReplacing.value = k
  apiKeyReplaceValue.value = ''
  apiKeyError.value = ''
}

async function doReplaceKey() {
  const k = apiKeyReplacing.value
  if (!k || !apiKeyReplaceValue.value) return
  apiKeyBusy.value = true
  apiKeyError.value = ''
  try {
    await api.updateApiKey(k.name, { value: apiKeyReplaceValue.value })
    apiKeyReplacing.value = null
    apiKeyReplaceValue.value = ''
    apiKeyFlash(`Value replaced for "${k.name}"`)
    await loadApiKeys()
  } catch (e: any) {
    apiKeyError.value = 'Replace failed: ' + (e.detail || e.message)
  } finally {
    apiKeyBusy.value = false
  }
}

onMounted(loadApiKeys)
</script>

<style scoped>
.settings-v2 {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.settings-search .search-input {
  width: 100%;
  background: rgba(0, 0, 0, 0.3);
  border: 1px solid rgba(255, 255, 255, 0.15);
  border-radius: 6px;
  color: #fff;
  padding: 8px 10px;
  font-size: 13px;
  font-family: inherit;
  outline: none;
}
.settings-search .search-input:focus { border-color: #00ff88; }

/* The page itself never scrolls here: only .settings-main scrolls while the
 * tree column stays fixed beside it. */
.settings-body {
  display: flex;
  gap: 0;
  align-items: stretch;
  height: calc(100vh - 205px);
}

.settings-tree {
  width: 230px;
  flex-shrink: 0;
  border-right: 1px solid rgba(255, 255, 255, 0.08);
  padding-right: 10px;
  overflow-y: auto;
}
.tree-cat { margin-bottom: 2px; }
.tree-cat-header {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  background: none;
  border: none;
  color: #ddd;
  font-size: 0.85rem;
  font-weight: 600;
  padding: 5px 6px;
  cursor: pointer;
  text-align: left;
}
.tree-cat-header:hover { color: #fff; }
.chev {
  display: inline-block;
  font-size: 0.7rem;
  color: #888;
  transition: transform 0.15s;
}
.chev.open { transform: rotate(90deg); }
.tree-items { margin-left: 16px; }
.tree-item {
  display: block;
  width: 100%;
  text-align: left;
  background: none;
  border: none;
  border-left: 2px solid transparent;
  color: #999;
  font-size: 0.8rem;
  padding: 4px 8px;
  cursor: pointer;
}
.tree-item:hover {
  color: #fff;
  background: rgba(255, 255, 255, 0.05);
  border-left-color: #00ff88;
}
.tree-empty { color: #888; font-size: 0.8rem; padding: 8px; }

/* Content */
.settings-main {
  flex: 1;
  min-width: 0;
  padding-left: 24px;
  padding-right: 6px;
  overflow-y: auto;
}
.settings-section { margin-bottom: 28px; }
.section-title {
  font-size: 1.15rem;
  color: #eee;
  margin: 0 0 14px;
}
.setting-block {
  margin-bottom: 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}
.setting-block:last-child { border-bottom: none; }
.setting-label { font-weight: 600; font-size: 0.9rem; margin-bottom: 4px; color: #fff; }
.setting-hint {
  color: #888;
  font-size: 0.78rem;
  margin-bottom: 8px;
  line-height: 1.45;
}
.kv { display: flex; gap: 10px; margin-bottom: 6px; font-size: 0.85rem; }
.kv .k { color: #888; min-width: 130px; }
.kv .v { color: #fff; font-weight: 600; }
.settings-actions { display: flex; align-items: center; gap: 10px; margin-top: 10px; }

.form-input {
  background: rgba(0, 0, 0, 0.3);
  border: 1px solid rgba(255, 255, 255, 0.15);
  border-radius: 6px;
  color: #fff;
  padding: 8px 10px;
  font-size: 13px;
  font-family: inherit;
  outline: none;
  transition: border-color 0.2s;
}
.form-input:focus { border-color: #00ff88; }
.form-input.narrow { width: 220px; max-width: 100%; }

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
.btn-small { padding: 5px 10px; font-size: 11px; }
.btn-secondary { background: rgba(255, 255, 255, 0.1); color: white; }
.btn-secondary:hover:not(:disabled) { background: rgba(255, 255, 255, 0.15); }
.btn-danger-ghost {
  background: transparent;
  border: 1px solid rgba(255, 68, 68, 0.5);
  color: #ff6666;
}
.btn-danger-ghost:hover:not(:disabled) { background: rgba(255, 68, 68, 0.12); }

.form-error { color: #ff4444; font-size: 0.85rem; margin-top: 6px; }
.form-success { color: #00ff88; font-size: 0.85rem; margin-top: 6px; }

.import-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.file-input { color: #ccc; font-size: 0.8rem; }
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
.file-input::file-selector-button:hover { background: rgba(255, 255, 255, 0.15); }

.widget-list { display: flex; flex-direction: column; gap: 8px; }
.widget-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: rgba(0, 0, 0, 0.2);
  border-radius: 8px;
  padding: 10px 12px;
}
.widget-row-info { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.widget-row-name { color: #fff; font-weight: 600; font-size: 0.9rem; }
.widget-row-meta { color: #ff77aa; font-size: 0.72rem; font-family: monospace; }
.widget-row-desc {
  color: #888;
  font-size: 0.78rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pw-form { display: flex; flex-direction: column; gap: 10px; max-width: 480px; }

.api-key-row-actions { display: flex; gap: 6px; flex-shrink: 0; }

/* Live monitor meters (Settings > Hub > Live monitor) */
.monitor { display: flex; flex-direction: column; gap: 10px; max-width: 480px; }
.meter-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  font-size: 0.85rem;
  margin-bottom: 4px;
}
.meter-name { color: #ccc; }
.meter-val { color: #fff; font-weight: 600; }
.meter-track {
  height: 6px;
  border-radius: 3px;
  background: rgba(255, 255, 255, 0.08);
  overflow: hidden;
}
.meter-fill {
  height: 100%;
  border-radius: 3px;
  background: #00ff88;
  transition: width 0.4s;
}
.meter-fill.warn { background: #ffbb33; }
.meter-fill.bad { background: #ff4444; }
.monitor-sub { color: #888; font-size: 0.75rem; }

.log-level-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}
.log-level-name { color: #888; font-size: 0.8rem; min-width: 130px; }

@media (max-width: 768px) {
  .settings-body {
    flex-direction: column;
    height: auto;
  }
  .settings-tree {
    width: 100%;
    border-right: none;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    overflow-y: visible;
  }
  .settings-main {
    padding-left: 0;
    overflow-y: visible;
  }
}
</style>