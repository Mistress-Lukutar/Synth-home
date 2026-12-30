<template>
  <div class="panel-card" :class="{ disabled: !panel.is_enabled, editing: editMode, flow: flow }">
    <div class="panel-card-header">
      <template v-if="editMode">
        <!-- Edit mode: the properties sidebar owns everything; name is read-only. -->
        <h3 class="panel-name static">{{ panel.name }}</h3>
      </template>
      <template v-else>
        <div class="panel-header-left">
          <input
            v-if="editingName"
            v-model="nameEdit"
            ref="nameInput"
            class="panel-name-input"
            @blur="finishRename"
            @keyup.enter="finishRename"
          />
          <h3 v-else class="panel-name editable" @click="startRename">{{ panel.name }}</h3>
        </div>
        <div class="panel-actions">
          <button class="btn-icon" title="Toggle enabled" @click="toggleEnabled">
            {{ panel.is_enabled ? '●' : '○' }}
          </button>
        </div>
      </template>
    </div>
    <div class="panel-body">
      <!-- Devices panel: the Devices-tab card grid, adapted to the panel box
           (scrollable, auto-fill columns). Edit mode freezes interaction so
           drags reach the canvas move/resize gestures. -->
      <div v-if="isDevices" class="device-grid">
        <div v-if="store.state.devices.length === 0" class="device-empty">
          {{ store.state.isConnected ? 'No devices found' : 'Not connected' }}
        </div>
        <DeviceCard v-for="d in store.state.devices" :key="d.ieee" :device="d" />
      </div>
      <div v-else-if="loading" class="panel-loading">Loading…</div>
      <div v-else-if="uiNodes.length === 0" class="panel-placeholder">
        <span class="placeholder-icon">◈</span>
        <span class="placeholder-text">No UI nodes in graph</span>
      </div>
      <template v-else>
        <div
          v-for="node in displayNodes"
          :key="node.id"
          class="widget"
          :class="{ selected: editMode && selectedNodeId === node.id }"
          :style="widgetStyle(node)"
          @pointerdown="onWidgetPointerDown($event, node.id)"
          @pointermove="onWidgetPointerMove"
          @pointerup="onWidgetPointerUp"
        >
          <!-- Flow mode: ahead of a row's first widget this zero-height
               full-width item forces the line wrap. -->
          <div v-if="flowRowStarts.has(node.id)" class="flow-break" />
          <div
            class="widget-inner"
            :class="[innerClasses(node), { frozen: !panel.is_enabled }]"
            :style="innerStyle(node)"
          >
            <template v-if="node.type === 'panel_switch_input'">
              <span class="control-label">{{ node.data.label || 'Switch' }}</span>
              <label class="switch">
                <input
                  type="checkbox"
                  :checked="inputValues[node.id] || false"
                  @change="e => onInputChange(node.id, (e.target as HTMLInputElement).checked)"
                />
                <span class="slider"></span>
              </label>
            </template>
            <template v-else-if="node.type === 'panel_int_input'">
              <span class="control-label">{{ node.data.label || 'Value' }}</span>
              <input
                type="range"
                class="control-slider"
                :min="node.data.min ?? 0"
                :max="node.data.max ?? 255"
                :value="inputValues[node.id] ?? 0"
                @input="e => onInputChange(node.id, parseInt((e.target as HTMLInputElement).value))"
              />
              <span class="control-value">{{ inputValues[node.id] ?? 0 }}</span>
            </template>
            <template v-else-if="node.type === 'panel_button_input'">
              <button
                class="btn btn-small widget-button"
                :style="getButtonStyle(node)"
                @click="onInputChange(node.id, true)"
              >
                {{ node.data.label || 'Button' }}
              </button>
            </template>
            <template v-else-if="node.type === 'panel_int_output'">
              <span class="control-label">{{ node.data.label || 'Value' }}</span>
              <span class="output-value">{{ outputValues[node.id] ?? '-' }}</span>
            </template>
            <template v-else-if="node.type === 'panel_text_output'">
              <span class="control-label" :style="node.data.label_color ? { color: node.data.label_color } : undefined">{{ node.data.label || 'Status' }}</span>
              <span class="output-value" :style="node.data.value_color ? { color: node.data.value_color } : undefined">{{ outputValues[node.id] ?? '-' }}</span>
            </template>
            <template v-else-if="node.type === 'panel_float_output'">
              <span class="control-label">{{ node.data.label || 'Value' }}</span>
              <span class="output-value">{{ formatFloat(outputValues[node.id], node.data.decimals) }}{{ node.data.unit ? ' ' + node.data.unit : '' }}</span>
            </template>
            <template v-else-if="node.type === 'panel_chart'">
              <div class="chart-head">
                <span class="control-label">{{ node.data.label || 'Chart' }}</span>
                <span class="output-value">{{ chartCurrent(node.id) }}{{ node.data.unit ? ' ' + node.data.unit : '' }}</span>
              </div>
              <svg class="chart-svg" viewBox="0 0 100 32" preserveAspectRatio="none">
                <polyline
                  :points="chartPoints(node.id)"
                  fill="none"
                  stroke="#00ff88"
                  stroke-width="1"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
            </template>
            <template v-else-if="cw.isCustom(node.type)">
              <component
                v-if="cw.getComponent(node.type)"
                :is="cw.getComponent(node.type)"
                :values="outputValues[node.id] || {}"
                :config="customConfigFor(node)"
                :panel-id="panel.id"
                :node-id="node.id"
                :enabled="panel.is_enabled"
                @button="(port) => onCustomButton(node.id, port)"
              />
              <div v-else class="custom-widget-fallback">
                {{ cw.getError(node.type) ? '⚠ widget failed to load' : 'Loading widget…' }}
              </div>
            </template>
          </div>
          <template v-if="editMode && selectedNodeId === node.id">
            <div
              v-for="h in WIDGET_HANDLES"
              :key="h"
              class="widget-handle"
              :class="'h-' + h"
              @pointerdown="onWidgetHandleDown($event, node.id, h)"
              @pointermove="onWidgetHandleMove"
              @pointerup="onWidgetHandleUp"
            />
          </template>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { GRID_PX, WIDGET_MIN_W, WIDGET_MIN_H, useDashboard } from '../composables/useDashboard'
import type { WidgetLayout } from '../composables/useDashboard'
import type { Panel } from '../composables/useHubStore'
import { useHubStore } from '../composables/useHubStore'
import { useCustomWidgets } from '../composables/useCustomWidgets'
import { orderForFlow } from './dashboard/flow'
import DeviceCard from './DeviceCard.vue'
import * as api from '../api'

interface GraphNode {
  id: string
  type: string
  data: Record<string, any>
}

type WidgetHandle = 'nw' | 'ne' | 'sw' | 'se'

const INPUT_TYPES = ['panel_switch_input', 'panel_int_input', 'panel_button_input']
const OUTPUT_TYPES = ['panel_int_output', 'panel_text_output', 'panel_float_output', 'panel_chart']

/** Default widget sizes in grid units for nodes without a persisted layout. */
const DEFAULT_SIZE: Record<string, { w: number; h: number }> = {
  panel_switch_input: { w: 16, h: 4 },
  panel_int_input: { w: 28, h: 4 },
  panel_button_input: { w: 16, h: 5 },
  panel_int_output: { w: 22, h: 4 },
  panel_text_output: { w: 22, h: 4 },
  panel_float_output: { w: 22, h: 4 },
  panel_chart: { w: 36, h: 18 },
}

const WIDGET_HANDLES: WidgetHandle[] = ['nw', 'ne', 'sw', 'se']

const props = defineProps<{
  panel: Panel
  editMode: boolean
  selectedNodeId: string | null
  /** Compact view: widgets wrap in lines instead of using absolute boxes. */
  flow: boolean
}>()

const emit = defineEmits<{
  (e: 'update', id: number, data: Partial<Panel>): void
  (e: 'select-widget', nodeId: string | null): void
  (e: 'widget-layout', nodeId: string, layout: WidgetLayout): void
}>()

const store = useHubStore()
const dash = useDashboard()
const cw = useCustomWidgets()

/** Devices panels render the device-card grid instead of graph widgets. */
const isDevices = computed(() => props.panel.panel_type === 'devices')
const editingName = ref(false)
const nameEdit = ref('')
const nameInput = ref<HTMLInputElement | null>(null)
const loading = ref(true)
const graphNodes = ref<GraphNode[]>([])
const inputValues = ref<Record<string, any>>({})
/** Body-local widget boxes, grid units + quarter-turn rotation. */
const layouts = ref<Record<string, WidgetLayout>>({})

const outputValues = computed(() => {
  const outs: Record<string, any> = {}
  const panelOuts = store.state.panelOutputs[props.panel.id]
  if (panelOuts) {
    for (const [key, val] of Object.entries(panelOuts)) {
      if (key.startsWith('_out_')) {
        outs[key.slice(5)] = val
      }
    }
  }
  return outs
})

/** Render order: inputs first, then outputs, then custom widgets (graph order
 *  within each group). Custom widget nodes are those whose type is `custom.*`. */
const uiNodes = computed(() => [
  ...graphNodes.value.filter((n) => INPUT_TYPES.includes(n.type)),
  ...graphNodes.value.filter((n) => OUTPUT_TYPES.includes(n.type)),
  ...graphNodes.value.filter((n) => cw.isCustom(n.type)),
])

/* ---- flow mode (compact view) ----
 * buildLayouts gives every UI node a box, so the cast never hides a gap. */
const flowOrder = computed(() =>
  orderForFlow(uiNodes.value, (n) => layouts.value[n.id] as WidgetLayout),
)

/** Widgets in render order: flow mode lists them in reading order. */
const displayNodes = computed(() =>
  props.flow ? flowOrder.value.nodes : uiNodes.value,
)

/** Row-opening widgets; a line break is rendered ahead of each one. */
const flowRowStarts = computed(() => flowOrder.value.rowStarts)

function isValidLayout(v: unknown): v is WidgetLayout {
  if (typeof v !== 'object' || v === null) return false
  const l = v as Record<string, unknown>
  const boxOk = ['x', 'y', 'w', 'h'].every((k) => Number.isInteger(l[k]) && (l[k] as number) >= 0)
  return boxOk && [0, 90, 180, 270].includes(l.rot as number)
}

/**
 * Persisted layouts are used as-is; missing/invalid ones fall back to a
 * local-only stacked default (x=2, running cursor, h+2 gap). Defaults are
 * never persisted from here.
 */
/** Default box for a node type: custom widgets take their manifest size. */
function defaultSizeFor(type: string): { w: number; h: number } {
  const manifest = cw.getManifest(type)
  if (manifest) return manifest.default_size
  return DEFAULT_SIZE[type] ?? { w: 22, h: 4 }
}

function buildLayouts(): void {
  const out: Record<string, WidgetLayout> = {}
  let cursor = 2
  for (const node of uiNodes.value) {
    const raw = node.data?.layout
    if (isValidLayout(raw)) {
      out[node.id] = { x: raw.x, y: raw.y, w: raw.w, h: raw.h, rot: raw.rot }
    } else {
      const d = defaultSizeFor(node.type)
      out[node.id] = { x: 2, y: cursor, w: d.w, h: d.h, rot: 0 }
      cursor += d.h + 2
    }
  }
  layouts.value = out
}

// Custom widget manifests arrive asynchronously; rebuild default layouts when
// the catalogue changes so a not-yet-sized custom node gets its manifest box.
watch(() => cw.state.manifests, () => buildLayouts())

onMounted(async () => {
  if (isDevices.value) {
    // Device panels have no graph; the card grid reads the hub store.
    loading.value = false
    return
  }
  try {
    const graph = await api.getGraph(props.panel.id)
    graphNodes.value = graph.nodes || []
    const state = await api.getPanelState(props.panel.id)
    inputValues.value = state.inputs || {}
    // Seed output values (incl. custom widget values) for the initial paint.
    store.seedPanelOutputs(props.panel.id, state.outputs || {})
  } catch (e: any) {
    console.error('Failed to load panel graph:', e)
  } finally {
    loading.value = false
  }
  buildLayouts()
  void loadCharts()
})

// Graph edits from the properties sidebar (or the node editor) persist to the
// server; reload nodes + layouts when graphTick bumps so the canvas reflects
// them without a page refresh. Reloads never emit, so no feedback loop.
watch(() => dash.state.graphTick, () => {
  if (!isDevices.value) void reloadGraph()
})

async function reloadGraph(): Promise<void> {
  try {
    const graph = await api.getGraph(props.panel.id)
    graphNodes.value = graph.nodes || []
    buildLayouts()
    void loadCharts()
  } catch (e: any) {
    console.error('Failed to reload panel graph:', e)
  }
}

// Chart widgets pull their time series from the history REST API on mount and
// refresh when the backend records a new point (telemetry_recorded SSE event).
// There is no background polling: capture itself only happens when a scenario
// wires a trigger (e.g. trigger_interval) into a telemetry_record node.
const chartData = ref<Record<string, [number, number][]>>({})
watch(() => store.state.telemetryTick, () => void loadCharts())

async function loadCharts() {
  for (const node of graphNodes.value.filter((n) => n.type === 'panel_chart')) {
    const ieee = node.data?.device
    if (!ieee) continue
    const key = node.data?.key || 'power_w'
    const win = (Number(node.data?.window_minutes) || 60) * 60
    try {
      const res = await api.getDeviceHistory(ieee, key, win)
      chartData.value[node.id] = res.points || []
    } catch (e) {
      // keep stale points on transient failures
    }
  }
}

function formatFloat(v: unknown, decimals?: number): string {
  const n = Number(v)
  if (!Number.isFinite(n)) return '-'
  return n.toFixed(decimals ?? 1)
}

function chartCurrent(nodeId: string): string {
  const pts = chartData.value[nodeId] || []
  if (!pts.length) return '-'
  return formatFloat(pts[0][1], 1)
}

function chartPoints(nodeId: string): string {
  const pts = chartData.value[nodeId] || []
  if (pts.length < 2) return ''
  const sorted = [...pts].sort((a, b) => a[0] - b[0])
  const t0 = sorted[0][0]
  const t1 = sorted[sorted.length - 1][0]
  let vmin = Infinity
  let vmax = -Infinity
  for (const p of sorted) {
    vmin = Math.min(vmin, p[1])
    vmax = Math.max(vmax, p[1])
  }
  if (vmin === vmax) {
    vmin -= 1
    vmax += 1
  }
  const span = t1 - t0 || 1
  return sorted
    .map((p) => {
      const x = ((p[0] - t0) / span) * 100
      const y = 32 - ((p[1] - vmin) / (vmax - vmin)) * 32
      return `${x.toFixed(2)},${y.toFixed(2)}`
    })
    .join(' ')
}

async function onInputChange(nodeId: string, value: any) {
  inputValues.value[nodeId] = value
  try {
    await api.setPanelInput(props.panel.id, nodeId, value)
  } catch (e: any) {
    console.error('Input update failed:', e)
  }
}

/** Merge manifest param defaults with the node's inline-edited config. */
function customConfigFor(node: GraphNode): Record<string, any> {
  const manifest = cw.getManifest(node.type)
  const out: Record<string, any> = {}
  if (manifest) {
    for (const p of manifest.params) out[p.name] = p.default ?? null
  }
  const data = node.data || {}
  for (const key of Object.keys(data)) {
    if (key === 'layout') continue
    out[key] = data[key]
  }
  return out
}

/** A custom widget button press: forward {button: port} to the graph node. */
function onCustomButton(nodeId: string, port: string): void {
  void onInputChange(nodeId, { button: port })
}

function startRename() {
  nameEdit.value = props.panel.name
  editingName.value = true
  setTimeout(() => nameInput.value?.focus(), 0)
}

function finishRename() {
  editingName.value = false
  const trimmed = nameEdit.value.trim()
  if (trimmed && trimmed !== props.panel.name) {
    emit('update', props.panel.id, { name: trimmed })
  }
}

function toggleEnabled() {
  emit('update', props.panel.id, { is_enabled: !props.panel.is_enabled })
}

function getButtonStyle(node: GraphNode) {
  const color = node.data?.color || 'primary'
  const map: Record<string, string> = {
    primary: '#00ff88',
    secondary: '#888888',
    danger: '#ff4444',
    warning: '#ffaa00',
    info: '#00ccff',
  }
  const textMap: Record<string, string> = {
    primary: '#000',
    secondary: '#fff',
    danger: '#000',
    warning: '#000',
    info: '#000',
  }
  if (color === 'custom') {
    const bg = node.data?.custom_color || '#00ff88'
    return { backgroundColor: bg, color: '#000', width: '100%' }
  }
  return {
    backgroundColor: map[color] || '#00ff88',
    color: textMap[color] || '#000',
    width: '100%',
  }
}

/* ---- widget rendering / edit-mode interaction ---- */

function widgetStyle(node: GraphNode): Record<string, string> {
  const l = layouts.value[node.id]
  if (!l) return { display: 'none' }
  // Flow mode: the wrapper keeps no box; the inner carries the box instead.
  if (props.flow) return {}
  return {
    left: l.x * GRID_PX + 'px',
    top: l.y * GRID_PX + 'px',
    width: l.w * GRID_PX + 'px',
    height: l.h * GRID_PX + 'px',
    transform: 'rotate(' + l.rot + 'deg)',
  }
}

/**
 * Flow-mode box, set on the inner element (the flex item): its natural size
 * is the flex basis. Rotation is a canvas-only arrangement tool, so the
 * column shows every widget upright.
 */
function innerStyle(node: GraphNode): Record<string, string> {
  const l = layouts.value[node.id]
  if (!props.flow || !l) return {}
  return {
    flexBasis: l.w * GRID_PX + 'px',
    height: l.h * GRID_PX + 'px',
  }
}

function innerClasses(node: GraphNode): Record<string, boolean> {
  return {
    output: OUTPUT_TYPES.includes(node.type),
    chart: node.type === 'panel_chart',
    custom: cw.isCustom(node.type),
  }
}

interface WidgetMoveGesture {
  nodeId: string
  /** Layout captured at pointerdown (grid units, local frame). */
  start: WidgetLayout
  startX: number
  startY: number
  /** Element that received pointerdown (pointer capture target). */
  el: HTMLElement
  /** True once the pointer moved by at least one grid unit. */
  moved: boolean
}

let widgetMove: WidgetMoveGesture | null = null

function onWidgetPointerDown(e: PointerEvent, nodeId: string): void {
  if (!props.editMode || e.button !== 0) return
  // Never reach the canvas slot gesture: a widget press selects the widget
  // and starts a move gesture (resize handles stop propagation themselves).
  e.stopPropagation()
  e.preventDefault()
  emit('select-widget', nodeId)
  const start = layouts.value[nodeId]
  if (!start) return
  const el = e.currentTarget as HTMLElement
  try {
    el.setPointerCapture(e.pointerId)
  } catch {
    // synthetic pointers cannot be captured
  }
  widgetMove = { nodeId, start: { ...start }, startX: e.clientX, startY: e.clientY, el, moved: false }
}

function onWidgetPointerMove(e: PointerEvent): void {
  const g = widgetMove
  if (!g) return
  // Screen deltas map to grid units through the scene zoom.
  const z = dash.state.camera.zoom
  const dxU = Math.round((e.clientX - g.startX) / (GRID_PX * z))
  const dyU = Math.round((e.clientY - g.startY) / (GRID_PX * z))
  // Rotate the screen delta into the widget's local frame (by -rot), same as
  // the resize gesture, so diagonal moves stay intuitive when rotated.
  let ldx = dxU
  let ldy = dyU
  if (g.start.rot === 90) {
    ldx = dyU
    ldy = -dxU
  } else if (g.start.rot === 180) {
    ldx = -dxU
    ldy = -dyU
  } else if (g.start.rot === 270) {
    ldx = -dyU
    ldy = dxU
  }
  if (ldx === 0 && ldy === 0) return
  g.moved = true
  // Live preview in the local layouts ref; persisted on pointerup.
  layouts.value[g.nodeId] = {
    ...g.start,
    x: Math.max(0, g.start.x + ldx),
    y: Math.max(0, g.start.y + ldy),
  }
}

function onWidgetPointerUp(e: PointerEvent): void {
  const g = widgetMove
  if (!g) return
  widgetMove = null
  try {
    g.el.releasePointerCapture(e.pointerId)
  } catch {
    // synthetic pointers may not have a capture to release
  }
  if (!g.moved) return
  const next = layouts.value[g.nodeId]
  if (next) emit('widget-layout', g.nodeId, { ...next })
}

interface WidgetResizeGesture {
  nodeId: string
  handle: WidgetHandle
  /** Layout captured at pointerdown. */
  start: WidgetLayout
  startX: number
  startY: number
  el: HTMLElement
}

let widgetResize: WidgetResizeGesture | null = null

function onWidgetHandleDown(e: PointerEvent, nodeId: string, handle: WidgetHandle): void {
  if (e.button !== 0) return
  const start = layouts.value[nodeId]
  if (!start) return
  e.stopPropagation()
  e.preventDefault()
  const el = e.currentTarget as HTMLElement
  try {
    el.setPointerCapture(e.pointerId)
  } catch {
    // synthetic pointers cannot be captured
  }
  widgetResize = { nodeId, handle, start: { ...start }, startX: e.clientX, startY: e.clientY, el }
}

function onWidgetHandleMove(e: PointerEvent): void {
  const g = widgetResize
  if (!g) return
  const z = dash.state.camera.zoom
  const dxU = Math.round((e.clientX - g.startX) / (GRID_PX * z))
  const dyU = Math.round((e.clientY - g.startY) / (GRID_PX * z))
  // Rotate the screen delta into the widget's local frame (by -rot).
  let ldx = dxU
  let ldy = dyU
  if (g.start.rot === 90) {
    ldx = dyU
    ldy = -dxU
  } else if (g.start.rot === 180) {
    ldx = -dxU
    ldy = -dyU
  } else if (g.start.rot === 270) {
    ldx = -dyU
    ldy = dxU
  }
  const next: WidgetLayout = { ...g.start }
  if (g.handle === 'se') {
    next.w += ldx
    next.h += ldy
  } else if (g.handle === 'sw') {
    next.x += ldx
    next.w -= ldx
  } else if (g.handle === 'ne') {
    next.w += ldx
    next.y += ldy
    next.h -= ldy
  } else {
    next.x += ldx
    next.y += ldy
    next.w -= ldx
    next.h -= ldy
  }
  // Live preview in the local layouts ref; persisted on pointerup.
  layouts.value[g.nodeId] = {
    x: Math.max(0, Math.round(next.x)),
    y: Math.max(0, Math.round(next.y)),
    w: Math.max(WIDGET_MIN_W, Math.round(next.w)),
    h: Math.max(WIDGET_MIN_H, Math.round(next.h)),
    rot: g.start.rot,
  }
}

function onWidgetHandleUp(e: PointerEvent): void {
  const g = widgetResize
  if (!g) return
  widgetResize = null
  try {
    g.el.releasePointerCapture(e.pointerId)
  } catch {
    // synthetic pointers may not have a capture to release
  }
  const next = layouts.value[g.nodeId]
  if (!next) return
  const s = g.start
  if (next.x === s.x && next.y === s.y && next.w === s.w && next.h === s.h && next.rot === s.rot) {
    return
  }
  emit('widget-layout', g.nodeId, { ...next })
}
</script>

<style scoped>
.panel-card {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: rgba(255,255,255,0.05);
  border-radius: 12px;
  padding: 12px;
  backdrop-filter: blur(10px);
  overflow: hidden;
  transition: opacity 0.3s;
}
.panel-card.disabled {
  opacity: 0.5;
}

.panel-card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.panel-header-left {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
}

.panel-name {
  font-size: 0.95rem;
  font-weight: 600;
  color: #fff;
  margin: 0;
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.panel-name.editable {
  cursor: pointer;
}
.panel-name.editable:hover {
  color: #00ff88;
}

.panel-name-input {
  flex: 1;
  background: rgba(0,0,0,0.3);
  border: 1px solid rgba(0,255,136,0.3);
  border-radius: 6px;
  padding: 4px 8px;
  color: #fff;
  font-size: 0.95rem;
  outline: none;
}

.panel-actions {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}

.btn-icon {
  background: transparent;
  border: none;
  color: #888;
  cursor: pointer;
  font-size: 1rem;
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  transition: all 0.2s;
}
.btn-icon:hover {
  background: rgba(255,255,255,0.1);
  color: #fff;
}

.panel-body {
  flex: 1;
  min-height: 0;
  position: relative;
  overflow: hidden;
}

.panel-loading {
  text-align: center;
  color: #666;
  font-size: 0.85rem;
  padding: 20px;
}

/* Devices panel body: the Devices-page card grid inside the panel box.
 * Scrolls vertically; columns adapt to the panel width. */
.device-grid {
  height: 100%;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
  align-content: start;
  padding: 2px;
}
.device-grid .device-empty {
  grid-column: 1 / -1;
  text-align: center;
  color: #666;
  padding: 30px;
  font-style: italic;
}
/* Edit mode drags the panel, disabled panels take no input (view mode). */
.panel-card.editing .device-grid,
.panel-card.disabled .device-grid {
  pointer-events: none;
}
/* Flow mode (compact view): the grid takes the whole line and sizes itself. */
.panel-card.flow .device-grid {
  flex: 1 1 100%;
  height: auto;
  overflow: visible;
  grid-template-columns: 1fr;
}
@media (max-width: 768px) {
  .device-grid { grid-template-columns: 1fr; }
}

.panel-placeholder {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: #666;
}
.placeholder-icon {
  font-size: 1.5rem;
  opacity: 0.5;
}
.placeholder-text {
  font-size: 0.8rem;
}

/* Widget wrappers: absolutely positioned body-local grid boxes. */
.widget {
  position: absolute;
  transform-origin: center;
}
.panel-card.editing .widget {
  cursor: pointer;
}
.widget.selected {
  outline: 2px solid #00ff88;
  outline-offset: -2px;
  /* The rotate() transform creates a stacking context per wrapper; raise the
   * selected one so its resize handles stay above overlapping widgets. */
  z-index: 10;
}

/* Content clipping lives on the inner box so corner handles stay visible. */
.widget-inner {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  overflow: hidden;
}
.widget-inner.output {
  justify-content: space-between;
}

/* Disabled panel: widgets render but accept no interaction (view mode). */
.widget-inner.frozen {
  pointer-events: none;
}
.widget-inner.chart {
  flex-direction: column;
  align-items: stretch;
}

/* Custom widgets fill their box; the design module owns its internal layout. */
.widget-inner.custom {
  display: block;
  padding: 0;
  overflow: hidden;
}
.widget-inner.custom :deep(> *) {
  width: 100%;
  height: 100%;
}

/* Flow mode (compact view): the body wraps its widgets like text. The
 * wrapper keeps no box, so the inner is the flex item and a row break can
 * sit ahead of it as a sibling. A lone widget grows to the full line, a
 * widget wider than the line shrinks to it. */
.panel-card.flow .panel-body {
  display: flex;
  flex-wrap: wrap;
  align-content: flex-start;
  gap: 6px 8px;
}
.panel-card.flow .widget {
  display: contents;
}
.panel-card.flow .widget-inner {
  flex: 1 1 auto; /* the basis comes from the inline style */
  min-width: 0;
  max-width: 100%;
  justify-content: space-between;
}
/* Zero-height full-width item: forces the next widget onto a new line. */
.flow-break {
  flex: 0 0 100%;
  height: 0;
}
.panel-card.flow .panel-loading,
.panel-card.flow .panel-placeholder {
  flex-basis: 100%;
}
.panel-card.flow .panel-placeholder {
  position: static;
  padding: 20px 0;
}
.custom-widget-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  text-align: center;
  font-size: 0.75rem;
  color: #888;
  padding: 8px;
}

/* Edit mode: drags select/move wrappers, never touch real controls. */
.panel-card.editing .widget-inner {
  pointer-events: none;
}

.widget-handle {
  position: absolute;
  width: 8px;
  height: 8px;
  background: #00ff88;
  border-radius: 2px;
  transform: translate(-50%, -50%);
  pointer-events: auto;
  z-index: 5;
}
.widget-handle.h-nw { left: 0; top: 0; cursor: nwse-resize; }
.widget-handle.h-ne { left: 100%; top: 0; cursor: nesw-resize; }
.widget-handle.h-sw { left: 0; top: 100%; cursor: nesw-resize; }
.widget-handle.h-se { left: 100%; top: 100%; cursor: nwse-resize; }

/* Touch screens need a bigger grab area than the pointer-sized handles. */
@media (max-width: 768px) {
  .widget-handle {
    width: 16px;
    height: 16px;
  }
}

.control-label {
  font-size: 0.8rem;
  color: #aaa;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.control-value {
  font-size: 0.85rem;
  color: #fff;
  flex-shrink: 0;
}

.output-value {
  font-size: 0.9rem;
  color: #00ff88;
  font-weight: 600;
  flex-shrink: 0;
}

/* Chart widget */
.chart-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 4px;
  flex-shrink: 0;
}
.chart-svg {
  flex: 1;
  width: 100%;
  min-height: 0;
  display: block;
  background: rgba(255, 255, 255, 0.03);
  border-radius: 4px;
}

/* Toggle switch */
.switch {
  position: relative;
  display: inline-block;
  width: 40px;
  height: 22px;
  flex-shrink: 0;
}
.switch input {
  opacity: 0;
  width: 0;
  height: 0;
}
.slider {
  position: absolute;
  cursor: pointer;
  top: 0; left: 0; right: 0; bottom: 0;
  background-color: #444;
  transition: .3s;
  border-radius: 22px;
}
.slider:before {
  position: absolute;
  content: "";
  height: 16px;
  width: 16px;
  left: 3px;
  bottom: 3px;
  background-color: white;
  transition: .3s;
  border-radius: 50%;
}
input:checked + .slider {
  background-color: #00ff88;
}
input:checked + .slider:before {
  transform: translateX(18px);
}

.control-slider {
  flex: 1;
  min-width: 0;
  -webkit-appearance: none;
  height: 6px;
  border-radius: 3px;
  background: rgba(255,255,255,0.1);
  outline: none;
}
.control-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #00ff88;
  cursor: pointer;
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
.btn-small {
  padding: 5px 10px;
  font-size: 11px;
}
.widget-button {
  width: 100%;
  height: 100%;
  min-width: 0;
}
</style>