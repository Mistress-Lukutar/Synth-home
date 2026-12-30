<template>
  <div class="panel-modal-overlay" @click.self="$emit('close')">
    <div class="panel-modal">
      <div class="modal-header">
        <h3>Add Panel</h3>
        <button class="btn-icon" title="Close" @click="$emit('close')">×</button>
      </div>

      <div class="modal-body">
        <label class="field">
          <span>Type</span>
          <select v-model="panelType">
            <option value="graph">Graph (node widgets)</option>
            <option value="devices">Devices (card grid)</option>
          </select>
        </label>

        <!-- Devices panels pick a device (panel name = device name);
             graph panels take a free-form name. -->
        <label v-if="panelType === 'graph'" class="field">
          <span>Name</span>
          <input
            ref="nameInput"
            v-model.trim="name"
            type="text"
            placeholder="Panel name"
            @keydown.enter="onAdd"
          />
        </label>
        <label v-else class="field">
          <span>Device</span>
          <select v-model="deviceIeee">
            <option value="" disabled>Select device…</option>
            <option v-for="d in devices" :key="d.ieee" :value="d.ieee">
              {{ d.name || d.ieee }}
            </option>
          </select>
        </label>

        <div class="props-title">Geometry (grid units)</div>
        <div class="grid4">
          <label class="field">
            <span>X</span>
            <input v-model.number="box.x" type="number" min="0" />
          </label>
          <label class="field">
            <span>Y</span>
            <input v-model.number="box.y" type="number" min="0" />
          </label>
          <label class="field">
            <span>W</span>
            <input v-model.number="box.w" type="number" :min="PANEL_MIN_W" />
          </label>
          <label class="field">
            <span>H</span>
            <input v-model.number="box.h" type="number" :min="PANEL_MIN_H" />
          </label>
        </div>

        <div class="props-title">Preview</div>
        <div class="preview-canvas" :style="canvasStyle">
          <div class="preview-panel" :style="rectStyle">
            <span class="preview-name">{{ panelName || 'Panel' }}</span>
            <div v-if="panelType === 'devices'" class="preview-chips">
              <span v-for="i in 4" :key="i" class="preview-chip" />
            </div>
            <span v-else class="preview-icon">◈</span>
          </div>
        </div>
        <div class="preview-meta">{{ box.w }} × {{ box.h }} units at ({{ box.x }}, {{ box.y }})</div>
      </div>

      <div class="modal-footer">
        <button class="btn btn-primary" :disabled="!canAdd" @click="onAdd">Add</button>
        <button class="btn btn-secondary" @click="$emit('close')">Close</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  GRID_PX,
  PANEL_DEFAULT_H,
  PANEL_DEFAULT_W,
  PANEL_MIN_H,
  PANEL_MIN_W,
  clampBox,
  useDashboard,
} from '../../composables/useDashboard'
import type { Box, PanelCreatePayload } from '../../composables/useDashboard'
import { useHubStore } from '../../composables/useHubStore'

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'add', payload: PanelCreatePayload): void
}>()

const dash = useDashboard()
const hub = useHubStore()

const panelType = ref<'graph' | 'devices'>('graph')
const name = ref('')
const deviceIeee = ref('')
const box = ref<Box>({ x: 0, y: 0, w: PANEL_DEFAULT_W, h: PANEL_DEFAULT_H })
const nameInput = ref<HTMLInputElement | null>(null)

/** Known devices for the devices-type picker (live from the hub store). */
const devices = computed(() => hub.state.devices)

/** Effective panel name: free-form for graph, the device name for devices. */
const panelName = computed(() => {
  if (panelType.value === 'graph') return name.value
  const d = devices.value.find((x) => x.ieee === deviceIeee.value)
  return d ? d.name || d.ieee : ''
})

const canAdd = computed(() =>
  panelType.value === 'graph' ? !!name.value : !!deviceIeee.value,
)

// Open on the first free canvas slot; the user can fine-tune the geometry.
onMounted(() => {
  box.value = { ...dash.freeSlot() }
  nameInput.value?.focus()
})

/* ---- preview ----
 * The scene renders at 0.45 scale: grid lines every GRID_PX*scale px, the
 * panel rectangle at its authored position. */
const PREVIEW_SCALE = 0.45
const PREVIEW_H_PX = 170

const canvasStyle = computed(() => {
  const step = GRID_PX * PREVIEW_SCALE
  return {
    height: PREVIEW_H_PX + 'px',
    backgroundSize: `${step}px ${step}px, ${step}px ${step}px, ${step * 10}px ${step * 10}px, ${step * 10}px ${step * 10}px`,
  }
})

const rectStyle = computed(() => ({
  left: box.value.x * GRID_PX * PREVIEW_SCALE + 'px',
  top: box.value.y * GRID_PX * PREVIEW_SCALE + 'px',
  width: box.value.w * GRID_PX * PREVIEW_SCALE + 'px',
  height: box.value.h * GRID_PX * PREVIEW_SCALE + 'px',
}))

function onAdd(): void {
  if (!canAdd.value) return
  emit('add', {
    name: panelName.value,
    panelType: panelType.value,
    box: clampBox(box.value, PANEL_MIN_W, PANEL_MIN_H),
    deviceIeee: panelType.value === 'devices' ? deviceIeee.value : undefined,
  })
}
</script>

<style scoped>
.panel-modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.7);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}

.panel-modal {
  width: min(440px, 94vw);
  background: #1e1e1e;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
}
.modal-header h3 {
  font-size: 1rem;
  color: #fff;
  margin: 0;
}

.modal-body {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-y: auto;
}

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.8rem;
  color: #aaa;
}
.field input,
.field select {
  width: 100%;
  background: rgba(0, 0, 0, 0.3);
  border: 1px solid rgba(255, 255, 255, 0.15);
  border-radius: 6px;
  color: #fff;
  padding: 6px 8px;
  font-size: 0.85rem;
  outline: none;
}
.field input:focus,
.field select:focus {
  border-color: #00ff88;
}

.grid4 {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
}

.props-title {
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #aaa;
}

/* Preview: the edit-mode grid background at preview scale. */
.preview-canvas {
  position: relative;
  overflow: hidden;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  background-color: rgba(0, 0, 0, 0.25);
  background-image:
    linear-gradient(to right, rgba(255, 255, 255, 0.05) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(255, 255, 255, 0.05) 1px, transparent 1px),
    linear-gradient(to right, rgba(255, 255, 255, 0.09) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(255, 255, 255, 0.09) 1px, transparent 1px);
}
.preview-panel {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(0, 255, 136, 0.5);
  border-radius: 6px;
  overflow: hidden;
}
.preview-name {
  font-size: 0.7rem;
  color: #ccc;
  max-width: 90%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.preview-icon {
  color: #666;
  font-size: 1.1rem;
}
.preview-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 3px;
  justify-content: center;
  padding: 0 6px;
}
.preview-chip {
  width: 34%;
  height: 8px;
  border-radius: 3px;
  background: rgba(255, 255, 255, 0.12);
}
.preview-meta {
  font-size: 0.75rem;
  color: #888;
  font-family: monospace;
}

.btn {
  padding: 6px 14px;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.5px;
  transition: all 0.2s;
}
.btn:disabled { opacity: 0.4; cursor: not-allowed; }
.btn-secondary {
  background: rgba(255, 255, 255, 0.1);
  color: white;
}
.btn-secondary:hover {
  background: rgba(255, 255, 255, 0.15);
}
.btn-primary {
  background: #00ff88;
  color: #000;
}
.btn-primary:hover:not(:disabled) {
  background: #00dd77;
}

.btn-icon {
  background: transparent;
  border: none;
  color: #888;
  cursor: pointer;
  font-size: 1.4rem;
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
}
.btn-icon:hover {
  background: rgba(255, 255, 255, 0.1);
  color: #fff;
}
</style>