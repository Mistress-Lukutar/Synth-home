<template>
  <div class="devices-page">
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

    <!-- Groups: one command (groupcast) to every member device -->
    <div class="control-panel">
      <div class="panel-header">
        <h2 class="panel-title">Groups</h2>
        <button class="btn btn-secondary btn-small" @click="toggleCreate">
          {{ showCreate ? 'Cancel' : 'New group' }}
        </button>
      </div>

      <form v-if="showCreate" class="group-form" @submit.prevent="onCreate">
        <input v-model="newName" class="group-input" placeholder="Group name" required />
        <input v-model="newDesc" class="group-input" placeholder="Description (optional)" />
        <div class="member-picker">
          <label v-for="d in store.state.devices" :key="d.ieee" class="member-check">
            <input
              type="checkbox"
              :checked="newMembers.includes(d.ieee)"
              @change="toggleMember(newMembers, d.ieee)"
            />
            {{ d.name || d.ieee }}
          </label>
          <span v-if="!store.state.devices.length" class="group-hint">No devices yet</span>
        </div>
        <div>
          <button type="submit" class="btn btn-secondary btn-small" :disabled="busy || !newName.trim()">
            {{ busy ? 'Working…' : 'Create' }}
          </button>
        </div>
      </form>

      <div v-if="groupError" class="group-error">{{ groupError }}</div>
      <div v-if="syncWarn" class="group-warn">{{ syncWarn }}</div>

      <div v-if="groups.length" class="group-list">
        <div v-for="g in groups" :key="g.id" class="group-row">
          <div class="group-row-head">
            <span class="group-name">{{ g.name }}</span>
            <span class="group-addr">0x{{ g.address.toString(16).toUpperCase().padStart(4, '0') }}</span>
            <span class="group-count">{{ g.members.length }} devices</span>
            <button class="btn btn-icon" @click="toggleEdit(g.id)">
              {{ editingId === g.id ? '▴' : '▾' }}
            </button>
            <button class="btn btn-icon group-del" title="Delete group" @click="onDelete(g)">×</button>
          </div>
          <div v-if="editingId === g.id" class="member-picker">
            <label v-for="d in store.state.devices" :key="d.ieee" class="member-check">
              <input
                type="checkbox"
                :checked="editMembers.includes(d.ieee)"
                @change="toggleMember(editMembers, d.ieee)"
              />
              {{ d.name || d.ieee }}
            </label>
            <div>
              <button class="btn btn-secondary btn-small" :disabled="busy" @click="saveMembers(g)">
                Save members
              </button>
            </div>
          </div>
          <div v-else class="member-chips">
            <span v-for="ieee in g.members" :key="ieee" class="chip">{{ nameOf(ieee) }}</span>
            <span v-if="!g.members.length" class="group-hint">no members</span>
          </div>
        </div>
      </div>
      <p v-else class="group-hint">
        No groups yet. A group joins devices under one Zigbee address: the graph can
        then address the whole group with a single groupcast command.
      </p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useHubStore } from '../composables/useHubStore'
import * as api from '../api'
import type { GroupInfo } from '../api'
import DeviceCard from './DeviceCard.vue'

const store = useHubStore()

async function onRefresh() {
  await store.refreshDevices()
  await store.pollDevices()
}

/* ---- groups ---- */
const groups = ref<GroupInfo[]>([])
const showCreate = ref(false)
const editingId = ref<number | null>(null)
const newName = ref('')
const newDesc = ref('')
const newMembers = ref<string[]>([])
const editMembers = ref<string[]>([])
const busy = ref(false)
const groupError = ref('')
const syncWarn = ref('')

function nameOf(ieee: string): string {
  const d = store.state.devices.find((x) => x.ieee === ieee)
  return d?.name || ieee
}

function toggleMember(list: string[], ieee: string) {
  const i = list.indexOf(ieee)
  if (i >= 0) list.splice(i, 1)
  else list.push(ieee)
}

function toggleCreate() {
  showCreate.value = !showCreate.value
  newName.value = ''
  newDesc.value = ''
  newMembers.value = []
  groupError.value = ''
}

function toggleEdit(id: number) {
  if (editingId.value === id) {
    editingId.value = null
    return
  }
  const g = groups.value.find((x) => x.id === id)
  editingId.value = id
  editMembers.value = g ? [...g.members] : []
}

function reportSync(res: GroupInfo | null | undefined) {
  const failed = res?.sync?.failed || {}
  const keys = Object.keys(failed)
  syncWarn.value = keys.length
    ? `Membership sync failed for: ${keys.map((k) => nameOf(k)).join(', ')}`
    : ''
}

async function loadGroups() {
  try {
    groups.value = await api.listGroups()
  } catch (e: any) {
    groupError.value = 'Failed to load groups: ' + (e.detail || e.message)
  }
}

async function onCreate() {
  busy.value = true
  groupError.value = ''
  syncWarn.value = ''
  try {
    await api.createGroup({
      name: newName.value.trim(),
      description: newDesc.value.trim() || null,
      members: [...newMembers.value],
    })
    showCreate.value = false
    await loadGroups()
  } catch (e: any) {
    groupError.value = 'Create failed: ' + (e.detail || e.message)
  } finally {
    busy.value = false
  }
}

async function saveMembers(g: GroupInfo) {
  busy.value = true
  groupError.value = ''
  syncWarn.value = ''
  try {
    const res = await api.updateGroup(g.id, { members: [...editMembers.value] })
    reportSync(res)
    editingId.value = null
    await loadGroups()
  } catch (e: any) {
    groupError.value = 'Update failed: ' + (e.detail || e.message)
  } finally {
    busy.value = false
  }
}

async function onDelete(g: GroupInfo) {
  if (!confirm(`Delete group "${g.name}"? Members stay in the hub, they only leave the group.`)) return
  busy.value = true
  groupError.value = ''
  syncWarn.value = ''
  try {
    const res = await api.deleteGroup(g.id)
    reportSync(res as unknown as GroupInfo)
    await loadGroups()
  } catch (e: any) {
    groupError.value = 'Delete failed: ' + (e.detail || e.message)
  } finally {
    busy.value = false
  }
}

onMounted(loadGroups)
</script>

<style scoped>
.devices-page {
  display: flex;
  flex-direction: column;
  gap: 20px;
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

/* Groups */
.group-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 14px;
}
.group-input {
  background: rgba(0,0,0,0.3);
  border: 1px solid rgba(255,255,255,0.15);
  border-radius: 6px;
  color: #fff;
  padding: 8px 10px;
  font-size: 13px;
  outline: none;
}
.group-input:focus { border-color: #00ff88; }
.member-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  background: rgba(0,0,0,0.2);
  border-radius: 8px;
  padding: 10px;
  max-height: 180px;
  overflow-y: auto;
}
.member-check {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #ccc;
  font-size: 0.82rem;
  cursor: pointer;
}
.member-check input { accent-color: #00ff88; }
.group-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.group-row {
  background: rgba(0,0,0,0.2);
  border-radius: 8px;
  padding: 10px 12px;
}
.group-row-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.group-name { color: #fff; font-weight: 600; font-size: 0.9rem; }
.group-addr {
  color: #00ffcc;
  font-family: monospace;
  font-size: 0.75rem;
}
.group-count { color: #888; font-size: 0.75rem; margin-right: auto; }
.btn-icon {
  background: transparent;
  border: none;
  color: #888;
  cursor: pointer;
  font-size: 0.95rem;
  padding: 2px 6px;
  border-radius: 6px;
}
.btn-icon:hover { background: rgba(255,255,255,0.1); color: #fff; }
.group-del:hover { color: #ff6666; }
.member-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.chip {
  background: rgba(0,255,136,0.12);
  color: #00ff88;
  border-radius: 10px;
  padding: 2px 10px;
  font-size: 0.75rem;
}
.group-hint { color: #666; font-size: 0.8rem; font-style: italic; }
.group-error { color: #ff4444; font-size: 0.85rem; margin-bottom: 8px; }
.group-warn { color: #ffaa00; font-size: 0.85rem; margin-bottom: 8px; }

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