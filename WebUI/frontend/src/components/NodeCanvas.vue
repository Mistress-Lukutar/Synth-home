<template>
  <div ref="wrapperRef" class="canvas-wrapper">
    <canvas
      ref="canvasRef"
      class="node-canvas"
      @mousedown="onMouseDown"
      @mousemove="onMouseMove"
      @mouseup="onMouseUp"
      @wheel.prevent="onWheel"
      @contextmenu.prevent
      tabindex="0"
      @keydown="onKeyDown"
    />
    <div class="field-layer">
      <div
        v-for="fo in fieldOverlays"
        :key="fo.key"
        class="field-row"
        :style="fo.style"
        @mousedown.stop
        @wheel.prevent="onWheel"
      >
        <span
          class="field-socket"
          :class="{ armed: mouseState.mode === 'dragConnection' && !mouseState.connectFromField, lit: fo.connected }"
          :style="{
            borderColor: portColor(fo.socketType),
            background: fo.connected ? portColor(fo.socketType) : 'transparent',
            width: `${8 * camera.zoom}px`,
            height: `${8 * camera.zoom}px`,
          }"
          @mousedown.stop="onSocketMouseDown(fo)"
        />
        <span
          class="field-socket-hit"
          @mousedown.stop="onSocketMouseDown(fo)"
        />
        <span class="field-label">{{ fo.label }}</span>
        <template v-if="!fo.connected">
          <input
            v-if="fo.type === 'text'"
            :value="fo.value"
            class="overlay-input"
            @change="commitField(fo, $event)"
            @keydown.enter="commitField(fo, $event)"
          />
          <input
            v-else-if="fo.type === 'number'"
            :value="fo.value"
            type="number"
            class="overlay-input"
            @change="commitField(fo, $event)"
            @keydown.enter="commitField(fo, $event)"
          />
          <input
            v-else-if="fo.type === 'checkbox'"
            :checked="fo.value"
            type="checkbox"
            class="overlay-checkbox"
            @change="commitField(fo, $event)"
          />
          <input
            v-else-if="fo.type === 'color'"
            :value="fo.value"
            type="color"
            class="overlay-color"
            @change="commitField(fo, $event)"
          />
          <input
            v-if="fo.type === 'color'"
            :value="fo.value"
            type="text"
            class="overlay-input overlay-hex"
            placeholder="#rrggbb"
            @change="commitField(fo, $event)"
            @keydown.enter="commitField(fo, $event)"
          />
          <input
            v-else-if="fo.type === 'time'"
            :value="fo.value"
            type="time"
            class="overlay-input"
            @change="commitField(fo, $event)"
          />
          <input
            v-else-if="fo.type === 'range'"
            :value="fo.value"
            type="range"
            :min="fo.min"
            :max="fo.max"
            :step="fo.step"
            class="overlay-range"
            @change="commitField(fo, $event)"
          />
          <select
            v-else-if="fo.type === 'device_select'"
            :value="fo.value"
            class="overlay-select"
            @change="commitField(fo, $event)"
          >
            <option value="">— Select device —</option>
            <option v-for="dev in devices" :key="dev.ieee" :value="dev.ieee">
              {{ dev.name || dev.ieee }}
            </option>
          </select>
          <select
            v-else-if="fo.type === 'group_select'"
            :value="fo.value !== undefined && fo.value !== null ? String(fo.value) : ''"
            class="overlay-select"
            @change="commitField(fo, $event)"
          >
            <option value="">— Select group —</option>
            <!-- The graph stores the ZCL group address: membership sync and
                 groupcast both address the Zigbee group, not the DB row id. -->
            <option v-for="g in groups" :key="g.id" :value="String(g.address)">
              {{ g.name || `Group ${g.address}` }}
            </option>
          </select>
          <select
            v-else-if="fo.type === 'select'"
            :value="fo.value"
            class="overlay-select"
            @change="commitField(fo, $event)"
          >
            <option v-for="opt in fo.options" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
          <span v-else class="field-unknown">{{ fo.type }}</span>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch, computed } from 'vue'
import { categoryColor, portColor, effectivePortType } from '../graphTheme'

interface NodeTypeMeta {
  type: string
  category: string
  label: string
  inputs: { name: string; label: string; type: string }[]
  outputs: { name: string; label: string; type: string }[]
  config_fields?: any[]
}

interface FieldOverlay {
  key: string
  nodeId: string
  fieldName: string
  label: string
  type: string
  value: any
  options?: { value: any; label: string }[]
  min?: number
  max?: number
  step?: number
  style: Record<string, string>
  socketType: string
  connected: boolean
  socketScreen: { x: number; y: number }
}

/** Config-field type -> data type used for its value-socket colour. */
const FIELD_SOCKET_TYPE: Record<string, string> = {
  checkbox: 'bool',
  number: 'int',
  range: 'int',
  color: 'color',
  text: 'string',
  time: 'string',
  select: 'string',
  device_select: 'device',
  group_select: 'device',
}

interface CanvasNode {
  id: string
  type: string
  pos: { x: number; y: number }
  data: Record<string, any>
}

interface CanvasConnection {
  id: string
  from: { node: string; output: string }
  to: { node: string; input: string }
}

interface Camera {
  x: number
  y: number
  zoom: number
}

interface DeviceInfo {
  ieee: string
  name?: string
}

const props = defineProps<{
  nodes: CanvasNode[]
  connections: CanvasConnection[]
  registry: Record<string, NodeTypeMeta[]>
  selectedNodeIds?: string[]
  devices?: DeviceInfo[]
  groups?: { id: number; address: number; name?: string }[]
}>()

const emit = defineEmits<{
  (e: 'updateNodes', nodes: CanvasNode[]): void
  (e: 'updateConnections', connections: CanvasConnection[]): void
  (e: 'selectNodes', ids: string[]): void
  (e: 'addNode', type: string, pos: { x: number; y: number }): void
  (e: 'updateNodeData', nodeId: string, data: Record<string, any>): void
  /** Opened on mousedown of a drag gesture (move/connect/select-box). */
  (e: 'gestureBegin'): void
  /** Closed on mouseup, so a whole drag is one undo step. */
  (e: 'gestureEnd'): void
}>()

const wrapperRef = ref<HTMLDivElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const ctxRef = ref<CanvasRenderingContext2D | null>(null)

const camera = ref<Camera>({ x: 0, y: 0, zoom: 1 })

// Clipboard for copy-paste
const clipboard = ref<{
  nodes: CanvasNode[]
  connections: CanvasConnection[]
} | null>(null)

/** World position of a config field's value socket (left edge of its row). */
function fieldSocketWorldPos(
  node: CanvasNode,
  fieldName: string,
): { x: number; y: number } | null {
  const meta = getNodeMeta(node.type)
  if (!meta?.config_fields) return null
  const idx = meta.config_fields.findIndex((f: any) => f.name === fieldName)
  if (idx < 0) return null
  const inputCount = meta.inputs?.length || 0
  const outputCount = meta.outputs?.length || 0
  const bodyHeight = Math.max(inputCount, outputCount) * PORT_HEIGHT + NODE_PADDING * 2
  const configStartY = node.pos.y + HEADER_HEIGHT + bodyHeight + NODE_PADDING / 2
  return {
    x: node.pos.x + CONFIG_FIELD_PADDING + 6,
    y: configStartY + idx * CONFIG_FIELD_HEIGHT + CONFIG_FIELD_HEIGHT / 2,
  }
}

// Always-on inline config inputs: one positioned DOM control per config field
// of every node, painted over the canvas. Values are bound one-way (`:value`)
// and committed on change, so typing is never clobbered by re-renders (the
// bound value only changes after a commit).
const fieldOverlays = computed<FieldOverlay[]>(() => {
  const out: FieldOverlay[] = []
  for (const node of props.nodes) {
    const meta = getNodeMeta(node.type)
    if (!meta?.config_fields?.length) continue
    const inputCount = meta.inputs?.length || 0
    const outputCount = meta.outputs?.length || 0
    const bodyHeight = Math.max(inputCount, outputCount) * PORT_HEIGHT + NODE_PADDING * 2
    const configStartY = node.pos.y + HEADER_HEIGHT + bodyHeight + NODE_PADDING / 2
    for (let i = 0; i < meta.config_fields.length; i++) {
      const field = meta.config_fields[i]
      const fy = configStartY + i * CONFIG_FIELD_HEIGHT
      const screen = worldToScreen(node.pos.x + CONFIG_FIELD_PADDING, fy)
      const width = (getNodeWidth(node) - CONFIG_FIELD_PADDING * 2) * camera.value.zoom
      // Slightly shorter than the row pitch so consecutive fields keep a gap.
      const height = (CONFIG_FIELD_HEIGHT - 4) * camera.value.zoom
      let value = node.data?.[field.name]
      if (value === undefined || value === null) value = field.default
      // Scale exactly with the node (no floors) so fields track zoom.
      const rowW = width
      const rowH = height
      const socketWorld = fieldSocketWorldPos(node, field.name)
      const socketScreen = socketWorld
        ? worldToScreen(socketWorld.x, socketWorld.y)
        : { x: screen.x, y: screen.y + rowH / 2 }
      out.push({
        key: `${node.id}:${field.name}`,
        nodeId: node.id,
        fieldName: field.name,
        label: field.label,
        type: field.type,
        value,
        options: field.options,
        min: field.min,
        max: field.max,
        step: field.step,
        style: {
          left: `${screen.x}px`,
          top: `${screen.y}px`,
          width: `${rowW}px`,
          height: `${rowH}px`,
          fontSize: `${Math.max(9, 10 * camera.value.zoom)}px`,
        },
        socketType: FIELD_SOCKET_TYPE[field.type] || 'any',
        connected: props.connections.some(
          (c) => c.to.node === node.id && c.to.input === `field:${field.name}`,
        ),
        socketScreen,
      })
    }
  }
  return out
})

function onSocketMouseDown(fo: FieldOverlay) {
  const state = mouseState.value
  state.connectToPort = null
  if (fo.connected) {
    // Unplug a connected field socket: drop the wire and re-drag from its source.
    const conn = props.connections.find(
      (c) => c.to.node === fo.nodeId && c.to.input === `field:${fo.fieldName}`,
    )
    if (!conn) return
    emit('updateConnections', props.connections.filter((c) => c !== conn))
    state.mode = 'dragConnection'
    state.connectFrom = { nodeId: conn.from.node, output: conn.from.output }
    state.connectFromField = null
  } else {
    // Reverse drag from an unconnected socket: the wire is finished by
    // dropping it on a matching output port.
    state.mode = 'dragConnection'
    state.connectFrom = null
    state.connectFromField = { nodeId: fo.nodeId, fieldName: fo.fieldName, socketType: fo.socketType }
  }
  emit('gestureBegin')
  _attachGlobalListeners()
  render()
}

function commitField(fo: FieldOverlay, e: Event) {
  const el = e.target as HTMLInputElement
  let value: any
  if (fo.type === 'checkbox') {
    value = el.checked
  } else if (fo.type === 'number' || fo.type === 'range') {
    const n = parseFloat(el.value)
    value = Number.isNaN(n) ? fo.value : n
  } else {
    value = el.value
  }
  emit('updateNodeData', fo.nodeId, { [fo.fieldName]: value })
}

// Mouse interaction state
const mouseState = ref<{
  mode: 'idle' | 'dragNode' | 'panCamera' | 'dragConnection' | 'selectBox' | 'resizeNode'
  startX: number
  startY: number
  lastX: number
  lastY: number
  dragNodeId: string | null
  dragNodeOrigins: Record<string, { x: number; y: number }> | null
  connectFrom: { nodeId: string; output: string } | null
  /** Set when the drag started on a field socket (wire ends on an output port). */
  connectFromField: { nodeId: string; fieldName: string; socketType: string } | null
  connectToPort: { nodeId: string; input: string } | null
  resizeNodeId: string | null
  resizeEdge: 'e' | 's' | null
  resizeStartW: number
  resizeStartH: number
}>({
  mode: 'idle',
  startX: 0,
  startY: 0,
  lastX: 0,
  lastY: 0,
  dragNodeId: null,
  dragNodeOrigins: null,
  connectFrom: null,
  connectFromField: null,
  connectToPort: null,
  resizeNodeId: null,
  resizeEdge: null,
  resizeStartW: 0,
  resizeStartH: 0,
})

// Node dimensions
const NODE_WIDTH = 180
const HEADER_HEIGHT = 28
const PORT_HEIGHT = 24
const PORT_RADIUS = 6
const NODE_PADDING = 8
const CONFIG_FIELD_HEIGHT = 22
const CONFIG_FIELD_PADDING = 6
const MIN_NODE_WIDTH = 120
const MAX_NODE_SIZE = 800
/** Grab tolerance (world px) around the right/bottom edges of a selected node. */
const RESIZE_EDGE_TOLERANCE = 6

function getNodeMeta(type: string): NodeTypeMeta | undefined {
  for (const cat of Object.values(props.registry)) {
    const found = cat.find((n) => n.type === type)
    if (found) return found
  }
}

/** User-resized width (data.size.w), clamped; falls back to the default. */
function getNodeWidth(node: CanvasNode): number {
  const w = node.data?.size?.w ?? NODE_WIDTH
  return Math.max(MIN_NODE_WIDTH, Math.min(MAX_NODE_SIZE, Math.round(w)))
}

function getNodeNaturalHeight(node: CanvasNode): number {
  const meta = getNodeMeta(node.type)
  const inputCount = meta?.inputs?.length || 0
  const outputCount = meta?.outputs?.length || 0
  const bodyHeight = Math.max(inputCount, outputCount) * PORT_HEIGHT + NODE_PADDING * 2
  const configCount = meta?.config_fields?.length || 0
  const configHeight = configCount > 0 ? configCount * CONFIG_FIELD_HEIGHT + NODE_PADDING : 0
  return HEADER_HEIGHT + bodyHeight + configHeight
}

/** Effective height: never below the natural content height (ports must fit). */
function getNodeHeight(node: CanvasNode): number {
  const natural = getNodeNaturalHeight(node)
  const stored = node.data?.size?.h ?? 0
  return Math.max(natural, Math.min(MAX_NODE_SIZE, Math.round(stored)))
}

const getCategoryColor = categoryColor
const getPortColor = portColor

/** Effective data type of a port (math ports follow the node's type config). */
function effPortType(node: CanvasNode, port: { name: string; type: string }): string {
  return effectivePortType(node.type, node.data, port.name, port.type)
}

// Transient red flash on a port when a type-incompatible wire is dropped.
const blockedFlash = ref<{ nodeId: string; portName: string } | null>(null)
let blockedTimer: ReturnType<typeof setTimeout> | undefined

function isBlockedPort(nodeId: string, portName: string): boolean {
  return blockedFlash.value?.nodeId === nodeId && blockedFlash.value?.portName === portName
}

function flashBlockedPort(nodeId: string, portName: string) {
  blockedFlash.value = { nodeId, portName }
  render()
  clearTimeout(blockedTimer)
  blockedTimer = setTimeout(() => {
    blockedFlash.value = null
    render()
  }, 700)
}

// Coordinate transforms
function screenToWorld(sx: number, sy: number): { x: number; y: number } {
  return {
    x: sx / camera.value.zoom - camera.value.x,
    y: sy / camera.value.zoom - camera.value.y,
  }
}

function worldToScreen(wx: number, wy: number): { x: number; y: number } {
  return {
    x: (wx + camera.value.x) * camera.value.zoom,
    y: (wy + camera.value.y) * camera.value.zoom,
  }
}

// Port position helpers
function getInputPortPos(node: CanvasNode, portIndex: number): { x: number; y: number } {
  return {
    x: node.pos.x,
    y: node.pos.y + HEADER_HEIGHT + NODE_PADDING + portIndex * PORT_HEIGHT + PORT_HEIGHT / 2,
  }
}

function getOutputPortPos(node: CanvasNode, portIndex: number): { x: number; y: number } {
  return {
    x: node.pos.x + getNodeWidth(node),
    y: node.pos.y + HEADER_HEIGHT + NODE_PADDING + portIndex * PORT_HEIGHT + PORT_HEIGHT / 2,
  }
}

// Hit testing
function hitTestPort(
  worldX: number,
  worldY: number,
): { nodeId: string; portName: string; isInput: boolean } | null {
  for (const node of props.nodes) {
    const meta = getNodeMeta(node.type)
    if (!meta) continue
    const h = getNodeHeight(node)
    // Quick bounds reject
    if (worldX < node.pos.x - PORT_RADIUS || worldX > node.pos.x + getNodeWidth(node) + PORT_RADIUS) continue
    if (worldY < node.pos.y || worldY > node.pos.y + h) continue

    // Check inputs
    for (let i = 0; i < meta.inputs.length; i++) {
      const p = getInputPortPos(node, i)
      const dx = worldX - p.x
      const dy = worldY - p.y
      if (dx * dx + dy * dy <= PORT_RADIUS * PORT_RADIUS * 2) {
        return { nodeId: node.id, portName: meta.inputs[i].name, isInput: true }
      }
    }
    // Check outputs
    for (let i = 0; i < meta.outputs.length; i++) {
      const p = getOutputPortPos(node, i)
      const dx = worldX - p.x
      const dy = worldY - p.y
      if (dx * dx + dy * dy <= PORT_RADIUS * PORT_RADIUS * 2) {
        return { nodeId: node.id, portName: meta.outputs[i].name, isInput: false }
      }
    }
  }
  return null
}

function hitTestNode(worldX: number, worldY: number): CanvasNode | null {
  // Iterate in reverse (top-most first)
  for (let i = props.nodes.length - 1; i >= 0; i--) {
    const node = props.nodes[i]
    const h = getNodeHeight(node)
    if (
      worldX >= node.pos.x &&
      worldX <= node.pos.x + getNodeWidth(node) &&
      worldY >= node.pos.y &&
      worldY <= node.pos.y + h
    ) {
      return node
    }
  }
  return null
}

/** Resize handle on the right ('e') or bottom ('s') edge of a selected node. */
function hitTestResizeEdge(
  worldX: number,
  worldY: number,
): { nodeId: string; edge: 'e' | 's' } | null {
  const selected = props.selectedNodeIds || []
  for (let i = props.nodes.length - 1; i >= 0; i--) {
    const node = props.nodes[i]
    if (!selected.includes(node.id)) continue
    const w = getNodeWidth(node)
    const h = getNodeHeight(node)
    const t = RESIZE_EDGE_TOLERANCE
    const nearRight =
      worldX >= node.pos.x + w - t && worldX <= node.pos.x + w + t
    const nearBottom =
      worldY >= node.pos.y + h - t && worldY <= node.pos.y + h + t
    if (nearRight && worldY >= node.pos.y - t && worldY <= node.pos.y + h + t) {
      return { nodeId: node.id, edge: 'e' }
    }
    if (nearBottom && worldX >= node.pos.x - t && worldX <= node.pos.x + w + t) {
      return { nodeId: node.id, edge: 's' }
    }
  }
  return null
}

function hitTestConfigField(
  worldX: number,
  worldY: number,
  node: CanvasNode,
): { fieldName: string; fieldType: string; fieldMeta: any } | null {
  const meta = getNodeMeta(node.type)
  if (!meta || !meta.config_fields?.length) return null
  const inputCount = meta.inputs?.length || 0
  const outputCount = meta.outputs?.length || 0
  const bodyHeight = Math.max(inputCount, outputCount) * PORT_HEIGHT + NODE_PADDING * 2
  const configStartY = node.pos.y + HEADER_HEIGHT + bodyHeight + NODE_PADDING / 2

  for (let i = 0; i < meta.config_fields.length; i++) {
    const fy = configStartY + i * CONFIG_FIELD_HEIGHT
    if (
      worldX >= node.pos.x + CONFIG_FIELD_PADDING &&
      worldX <= node.pos.x + getNodeWidth(node) - CONFIG_FIELD_PADDING &&
      worldY >= fy &&
      worldY <= fy + CONFIG_FIELD_HEIGHT
    ) {
      return {
        fieldName: meta.config_fields[i].name,
        fieldType: meta.config_fields[i].type,
        fieldMeta: meta.config_fields[i],
      }
    }
  }
  return null
}

// Rendering
function render() {
  const canvas = canvasRef.value
  const ctx = ctxRef.value
  if (!canvas || !ctx) return

  const w = canvas.width
  const h = canvas.height

  ctx.clearRect(0, 0, w, h)

  // Background
  ctx.fillStyle = '#161616'
  ctx.fillRect(0, 0, w, h)

  // Grid
  drawGrid(ctx, w, h)

  ctx.save()
  ctx.scale(camera.value.zoom, camera.value.zoom)
  ctx.translate(camera.value.x, camera.value.y)

  // Connections
  drawConnections(ctx)

  // Active connection line
  if (mouseState.value.connectFrom && mouseState.value.mode === 'dragConnection') {
    const fromNode = props.nodes.find((n) => n.id === mouseState.value.connectFrom!.nodeId)
    if (fromNode) {
      const meta = getNodeMeta(fromNode.type)
      const outIdx = meta?.outputs.findIndex((p) => p.name === mouseState.value.connectFrom!.output) ?? -1
      if (outIdx >= 0) {
        const fromPos = getOutputPortPos(fromNode, outIdx)
        const mouseWorld = screenToWorld(mouseState.value.lastX, mouseState.value.lastY)
        drawBezier(ctx, fromPos.x, fromPos.y, mouseWorld.x, mouseWorld.y, '#888')
      }
    }
  } else if (mouseState.value.connectFromField && mouseState.value.mode === 'dragConnection') {
    // Reverse drag: line runs from the field socket to the mouse.
    const cff = mouseState.value.connectFromField
    const toNode = props.nodes.find((n) => n.id === cff.nodeId)
    if (toNode) {
      const socket = fieldSocketWorldPos(toNode, cff.fieldName)
      if (socket) {
        const mouseWorld = screenToWorld(mouseState.value.lastX, mouseState.value.lastY)
        drawBezier(ctx, socket.x, socket.y, mouseWorld.x, mouseWorld.y, '#888')
      }
    }
  }

  // Nodes
  drawNodes(ctx)

  // Selection box
  if (mouseState.value.mode === 'selectBox') {
    const startWorld = screenToWorld(mouseState.value.startX, mouseState.value.startY)
    const endWorld = screenToWorld(mouseState.value.lastX, mouseState.value.lastY)
    const minX = Math.min(startWorld.x, endWorld.x)
    const maxX = Math.max(startWorld.x, endWorld.x)
    const minY = Math.min(startWorld.y, endWorld.y)
    const maxY = Math.max(startWorld.y, endWorld.y)
    ctx.fillStyle = 'rgba(0, 255, 136, 0.08)'
    ctx.fillRect(minX, minY, maxX - minX, maxY - minY)
    ctx.strokeStyle = 'rgba(0, 255, 136, 0.4)'
    ctx.lineWidth = 1
    ctx.strokeRect(minX, minY, maxX - minX, maxY - minY)
  }

  ctx.restore()
}

function drawGrid(ctx: CanvasRenderingContext2D, w: number, h: number) {
  const spacing = 20 * camera.value.zoom
  const offsetX = (camera.value.x * camera.value.zoom) % spacing
  const offsetY = (camera.value.y * camera.value.zoom) % spacing

  ctx.fillStyle = 'rgba(255,255,255,0.03)'
  for (let x = offsetX; x < w; x += spacing) {
    for (let y = offsetY; y < h; y += spacing) {
      ctx.beginPath()
      ctx.arc(x, y, 1, 0, Math.PI * 2)
      ctx.fill()
    }
  }
}

function drawBezier(
  ctx: CanvasRenderingContext2D,
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  color: string,
  width = 2,
) {
  const cp1x = x1 + Math.abs(x2 - x1) * 0.5
  const cp1y = y1
  const cp2x = x2 - Math.abs(x2 - x1) * 0.5
  const cp2y = y2

  ctx.beginPath()
  ctx.moveTo(x1, y1)
  ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, x2, y2)
  ctx.strokeStyle = color
  ctx.lineWidth = width
  ctx.stroke()
}

function drawConnections(ctx: CanvasRenderingContext2D) {
  for (const conn of props.connections) {
    const fromNode = props.nodes.find((n) => n.id === conn.from.node)
    const toNode = props.nodes.find((n) => n.id === conn.to.node)
    if (!fromNode || !toNode) continue

    const fromMeta = getNodeMeta(fromNode.type)
    const toMeta = getNodeMeta(toNode.type)
    if (!fromMeta || !toMeta) continue

    const outIdx = fromMeta.outputs.findIndex((p) => p.name === conn.from.output)
    if (outIdx < 0) continue
    const fromPos = getOutputPortPos(fromNode, outIdx)

    let toPos: { x: number; y: number }
    if (conn.to.input.startsWith('field:')) {
      const socket = fieldSocketWorldPos(toNode, conn.to.input.slice(6))
      if (!socket) continue
      toPos = socket
    } else {
      const inIdx = toMeta.inputs.findIndex((p) => p.name === conn.to.input)
      if (inIdx < 0) continue
      toPos = getInputPortPos(toNode, inIdx)
    }

    const color = getPortColor(effPortType(fromNode, fromMeta.outputs[outIdx]))
    drawBezier(ctx, fromPos.x, fromPos.y, toPos.x, toPos.y, color)
  }
}

function drawNodes(ctx: CanvasRenderingContext2D) {
  for (const node of props.nodes) {
    const meta = getNodeMeta(node.type)
    if (!meta) continue

    const w = getNodeWidth(node)
    const h = getNodeHeight(node)
    const isSelected = props.selectedNodeIds?.includes(node.id) ?? false

    // Shadow
    ctx.shadowColor = isSelected ? 'rgba(255,255,255,0.15)' : 'rgba(0,0,0,0.3)'
    ctx.shadowBlur = isSelected ? 12 : 6
    ctx.shadowOffsetX = 0
    ctx.shadowOffsetY = 2

    // Body
    ctx.fillStyle = '#222'
    ctx.beginPath()
    roundRect(ctx, node.pos.x, node.pos.y, w, h, 6)
    ctx.fill()

    ctx.shadowColor = 'transparent'
    ctx.shadowBlur = 0

    // Border
    ctx.strokeStyle = isSelected ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.08)'
    ctx.lineWidth = isSelected ? 2 : 1
    ctx.beginPath()
    roundRect(ctx, node.pos.x, node.pos.y, w, h, 6)
    ctx.stroke()

    // Header
    const catColor = getCategoryColor(meta.category)
    ctx.fillStyle = catColor + '20' // 12% opacity
    ctx.beginPath()
    roundRect(ctx, node.pos.x + 1, node.pos.y + 1, w - 2, HEADER_HEIGHT - 1, [6, 6, 0, 0])
    ctx.fill()

    // Header line
    ctx.strokeStyle = catColor
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.moveTo(node.pos.x, node.pos.y + HEADER_HEIGHT)
    ctx.lineTo(node.pos.x + w, node.pos.y + HEADER_HEIGHT)
    ctx.stroke()

    // Title (clipped to the node body so narrow nodes don't overflow)
    ctx.save()
    ctx.beginPath()
    ctx.rect(node.pos.x, node.pos.y, w, HEADER_HEIGHT)
    ctx.clip()
    ctx.fillStyle = '#eee'
    ctx.font = '600 12px sans-serif'
    ctx.textAlign = 'left'
    ctx.textBaseline = 'middle'
    ctx.fillText(meta.label, node.pos.x + 10, node.pos.y + HEADER_HEIGHT / 2)
    ctx.restore()

    // Inputs
    for (let i = 0; i < meta.inputs.length; i++) {
      const p = getInputPortPos(node, i)
      const port = meta.inputs[i]
      const color = isBlockedPort(node.id, port.name)
        ? '#ff3333'
        : getPortColor(effPortType(node, port))
      drawPort(ctx, p.x, p.y, color)
      ctx.fillStyle = '#aaa'
      ctx.font = '11px sans-serif'
      ctx.textAlign = 'left'
      ctx.fillText(port.label, p.x + 10, p.y)
    }

    // Outputs
    for (let i = 0; i < meta.outputs.length; i++) {
      const p = getOutputPortPos(node, i)
      const port = meta.outputs[i]
      const color = isBlockedPort(node.id, port.name)
        ? '#ff3333'
        : getPortColor(effPortType(node, port))
      drawPort(ctx, p.x, p.y, color)
      ctx.fillStyle = '#aaa'
      ctx.font = '11px sans-serif'
      ctx.textAlign = 'right'
      ctx.fillText(port.label, p.x - 10, p.y)
    }

    // Resize grips on the corners of a selected node (drag right/bottom edge).
    if (isSelected) {
      ctx.fillStyle = '#00ff88'
      const g = 3
      for (const [gx, gy] of [
        [node.pos.x, node.pos.y],
        [node.pos.x + w, node.pos.y],
        [node.pos.x, node.pos.y + h],
        [node.pos.x + w, node.pos.y + h],
      ] as const) {
        ctx.fillRect(gx - g, gy - g, g * 2, g * 2)
      }
    }
  }
}

function drawPort(ctx: CanvasRenderingContext2D, x: number, y: number, color: string) {
  ctx.beginPath()
  ctx.arc(x, y, PORT_RADIUS, 0, Math.PI * 2)
  ctx.fillStyle = '#1a1a1a'
  ctx.fill()
  ctx.strokeStyle = color
  ctx.lineWidth = 2
  ctx.stroke()
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number | number[],
) {
  const radii = Array.isArray(r) ? r : [r, r, r, r]
  ctx.moveTo(x + radii[0], y)
  ctx.lineTo(x + w - radii[1], y)
  ctx.quadraticCurveTo(x + w, y, x + w, y + radii[1])
  ctx.lineTo(x + w, y + h - radii[2])
  ctx.quadraticCurveTo(x + w, y + h, x + w - radii[2], y + h)
  ctx.lineTo(x + radii[3], y + h)
  ctx.quadraticCurveTo(x, y + h, x, y + h - radii[3])
  ctx.lineTo(x, y + radii[0])
  ctx.quadraticCurveTo(x, y, x + radii[0], y)
  ctx.closePath()
}

// Mouse handlers
function getMousePos(e: MouseEvent): { x: number; y: number } {
  const canvas = canvasRef.value!
  const rect = canvas.getBoundingClientRect()
  return {
    x: e.clientX - rect.left,
    y: e.clientY - rect.top,
  }
}

function onMouseDown(e: MouseEvent) {
  // Only left-click interacts with nodes/ports. Right-click or middle-click
  // always starts camera pan.
  if (e.button !== 0) {
    e.preventDefault()
    const m = getMousePos(e)
    const state = mouseState.value
    state.startX = m.x
    state.startY = m.y
    state.lastX = m.x
    state.lastY = m.y
    state.mode = 'panCamera'
    _attachGlobalListeners()
    return
  }

  canvasRef.value?.focus()
  const m = getMousePos(e)
  const world = screenToWorld(m.x, m.y)
  const state = mouseState.value

  state.startX = m.x
  state.startY = m.y
  state.lastX = m.x
  state.lastY = m.y

  // Check ports first
  const portHit = hitTestPort(world.x, world.y)
  if (portHit) {
    if (!portHit.isInput) {
      state.mode = 'dragConnection'
      state.connectFrom = { nodeId: portHit.nodeId, output: portHit.portName }
      state.connectFromField = null
      emit('gestureBegin')
      _attachGlobalListeners()
      render()
      return
    } else {
      // Drag from an input port: if a connection exists, remove it and start
      // a new drag from the source output so the wire can be re-plugged.
      const existing = props.connections.find(
        (c) => c.to.node === portHit.nodeId && c.to.input === portHit.portName,
      )
      if (existing) {
        const newConnections = props.connections.filter((c) => c !== existing)
        emit('updateConnections', newConnections)
        state.mode = 'dragConnection'
        state.connectFrom = { nodeId: existing.from.node, output: existing.from.output }
        state.connectFromField = null
        emit('gestureBegin')
        _attachGlobalListeners()
        render()
        return
      }
    }
  }

  // Selected node edge: start resizing (ports keep priority, see above).
  const resizeHit = hitTestResizeEdge(world.x, world.y)
  if (resizeHit) {
    const node = props.nodes.find((n) => n.id === resizeHit.nodeId)
    if (node) {
      state.mode = 'resizeNode'
      state.resizeNodeId = node.id
      state.resizeEdge = resizeHit.edge
      state.resizeStartW = getNodeWidth(node)
      state.resizeStartH = getNodeHeight(node)
      emit('gestureBegin')
      _attachGlobalListeners()
      render()
      return
    }
  }

  // Check node body (config fields are DOM inputs layered on top, so the
  // canvas only handles header/port/body drags and selection here).
  const nodeHit = hitTestNode(world.x, world.y)
  if (nodeHit) {
    // Multi-select handling
    const currentSelection = props.selectedNodeIds || []
    if (e.shiftKey) {
      // Toggle selection
      const newSelection = currentSelection.includes(nodeHit.id)
        ? currentSelection.filter((id) => id !== nodeHit.id)
        : [...currentSelection, nodeHit.id]
      emit('selectNodes', newSelection)
    } else if (!currentSelection.includes(nodeHit.id)) {
      emit('selectNodes', [nodeHit.id])
    }

    state.mode = 'dragNode'
    state.dragNodeId = nodeHit.id
    emit('gestureBegin')
    const selection = props.selectedNodeIds || []
    const idsToDrag = selection.includes(nodeHit.id) && selection.length > 1
      ? selection
      : [nodeHit.id]
    state.dragNodeOrigins = {}
    for (const id of idsToDrag) {
      const n = props.nodes.find((nn) => nn.id === id)
      if (n) state.dragNodeOrigins[id] = { ...n.pos }
    }
    _attachGlobalListeners()
    render()
    return
  }

  // Empty space — start selection box (or deselect if plain click)
  if (!e.shiftKey) {
    emit('selectNodes', [])
  }
  state.mode = 'selectBox'
  emit('gestureBegin')
  _attachGlobalListeners()
}

function onMouseMove(e: MouseEvent) {
  const m = getMousePos(e)
  const state = mouseState.value

  if (state.mode === 'dragNode' && state.dragNodeId && state.dragNodeOrigins) {
    const dx = (m.x - state.startX) / camera.value.zoom
    const dy = (m.y - state.startY) / camera.value.zoom
    const newNodes = props.nodes.map((n) => {
      const origin = state.dragNodeOrigins![n.id]
      if (origin) {
        return { ...n, pos: { x: origin.x + dx, y: origin.y + dy } }
      }
      return n
    })
    emit('updateNodes', newNodes)
  } else if (state.mode === 'resizeNode' && state.resizeNodeId) {
    const dx = (m.x - state.startX) / camera.value.zoom
    const dy = (m.y - state.startY) / camera.value.zoom
    const newNodes = props.nodes.map((n) => {
      if (n.id !== state.resizeNodeId) return n
      let w = state.resizeStartW
      let h = state.resizeStartH
      if (state.resizeEdge === 'e') w += dx
      if (state.resizeEdge === 's') h += dy
      w = Math.max(MIN_NODE_WIDTH, Math.min(MAX_NODE_SIZE, Math.round(w)))
      h = Math.max(getNodeNaturalHeight(n), Math.min(MAX_NODE_SIZE, Math.round(h)))
      return { ...n, data: { ...n.data, size: { w, h } } }
    })
    emit('updateNodes', newNodes)
  } else if (state.mode === 'panCamera') {
    camera.value.x += (m.x - state.lastX) / camera.value.zoom
    camera.value.y += (m.y - state.lastY) / camera.value.zoom
    render()
  } else if (state.mode === 'dragConnection') {
    // Highlight target port if hovering. A reverse drag (started on a field
    // socket) targets output ports; a normal drag targets input ports.
    const world = screenToWorld(m.x, m.y)
    const portHit = hitTestPort(world.x, world.y)
    if (state.connectFromField) {
      state.connectToPort =
        portHit && !portHit.isInput
          ? { nodeId: portHit.nodeId, input: portHit.portName }
          : null
    } else if (portHit && portHit.isInput) {
      state.connectToPort = { nodeId: portHit.nodeId, input: portHit.portName }
    } else {
      state.connectToPort = null
    }
    render()
  } else if (state.mode === 'selectBox') {
    render()
  } else if (state.mode === 'idle') {
    // Cursor feedback for the resize edges of selected nodes.
    const world = screenToWorld(m.x, m.y)
    const hit = hitTestResizeEdge(world.x, world.y)
    if (canvasRef.value) {
      canvasRef.value.style.cursor = hit
        ? hit.edge === 'e'
          ? 'ew-resize'
          : 'ns-resize'
        : ''
    }
  }

  state.lastX = m.x
  state.lastY = m.y
}

function onMouseUp(e: MouseEvent) {
  const state = mouseState.value
  if (state.mode === 'idle') return

  const m = getMousePos(e)

  if (state.mode === 'dragConnection' && state.connectFromField && state.connectToPort) {
    // Reverse drop: finished the wire on an output port -> connect it to the
    // field socket the drag started from. Types compare as effective types
    // (a Switch `result` is float/int/bool/string/color per its config).
    const cff = state.connectFromField
    const outNode = props.nodes.find((n) => n.id === state.connectToPort!.nodeId)
    const outPort = outNode
      ? getNodeMeta(outNode.type)?.outputs.find((p) => p.name === state.connectToPort!.input)
      : undefined
    if (outNode && outPort && outNode.id !== cff.nodeId) {
      const outT = effectivePortType(outNode.type, outNode.data, outPort.name, outPort.type)
      if (outT === cff.socketType) {
        const fieldInput = `field:${cff.fieldName}`
        const existing = props.connections.find(
          (c) => c.to.node === cff.nodeId && c.to.input === fieldInput,
        )
        const newConns = existing
          ? props.connections.filter((c) => c !== existing)
          : [...props.connections]
        newConns.push({
          id: `c_${Date.now()}_${Math.floor(Math.random() * 1000)}`,
          from: { node: outNode.id, output: outPort.name },
          to: { node: cff.nodeId, input: fieldInput },
        })
        emit('updateConnections', newConns)
      } else {
        flashBlockedPort(state.connectToPort.nodeId, state.connectToPort.input)
      }
    }
  } else if (state.mode === 'dragConnection' && state.connectFrom && !state.connectToPort) {
    // Dropped on a field value socket -> connect the field, hide its input.
    const socketHitR = Math.max(6, 6 * camera.value.zoom)
    const fo = fieldOverlays.value.find(
      (f) => Math.hypot(m.x - f.socketScreen.x, m.y - f.socketScreen.y) < socketHitR,
    )
    if (fo) {
      const srcNode = props.nodes.find((n) => n.id === state.connectFrom!.nodeId)
      const srcPort = srcNode
        ? getNodeMeta(srcNode.type)?.outputs.find((p) => p.name === state.connectFrom!.output)
        : undefined
      const srcT = srcNode && srcPort
        ? effectivePortType(srcNode.type, srcNode.data, srcPort.name, srcPort.type)
        : null
      if (srcPort && srcT === fo.socketType) {
        const existing = props.connections.find(
          (c) => c.to.node === fo.nodeId && c.to.input === `field:${fo.fieldName}`,
        )
        const newConns = existing
          ? props.connections.filter((c) => c !== existing)
          : [...props.connections]
        newConns.push({
          id: `c_${Date.now()}_${Math.floor(Math.random() * 1000)}`,
          from: { node: state.connectFrom.nodeId, output: state.connectFrom.output },
          to: { node: fo.nodeId, input: `field:${fo.fieldName}` },
        })
        emit('updateConnections', newConns)
      }
    }
  } else if (state.mode === 'dragConnection' && state.connectFrom && state.connectToPort) {
    // Create connection
    const fromNodeId = state.connectFrom.nodeId
    const fromOutput = state.connectFrom.output
    const toNodeId = state.connectToPort.nodeId
    const toInput = state.connectToPort.input

    // Prevent self-connection and type-incompatible wires.
    if (fromNodeId !== toNodeId) {
      const srcNode = props.nodes.find((n) => n.id === fromNodeId)
      const dstNode = props.nodes.find((n) => n.id === toNodeId)
      const srcPort = srcNode && getNodeMeta(srcNode.type)?.outputs.find((p) => p.name === fromOutput)
      const dstPort = dstNode && getNodeMeta(dstNode.type)?.inputs.find((p) => p.name === toInput)
      if (srcNode && dstNode && srcPort && dstPort) {
        const srcT = effectivePortType(srcNode.type, srcNode.data, srcPort.name, srcPort.type)
        const dstT = effectivePortType(dstNode.type, dstNode.data, dstPort.name, dstPort.type)
        if (srcT !== dstT) {
          // Flash the target port red and skip creation (gesture ends below).
          flashBlockedPort(toNodeId, toInput)
          state.connectToPort = null
        }
      }
      // Check if input already connected
      const existing = props.connections.find(
        (c) => c.to.node === toNodeId && c.to.input === toInput,
      )
      const newConnections = existing
        ? props.connections.filter((c) => !(c.to.node === toNodeId && c.to.input === toInput))
        : [...props.connections]

      newConnections.push({
        id: `c_${Date.now()}_${Math.floor(Math.random() * 1000)}`,
        from: { node: fromNodeId, output: fromOutput },
        to: { node: toNodeId, input: toInput },
      })
      emit('updateConnections', newConnections)
    }
  } else if (state.mode === 'dragNode') {
    // Snap all dragged nodes to grid
    const ids = state.dragNodeOrigins ? Object.keys(state.dragNodeOrigins) : []
    const newNodes = props.nodes.map((n) => {
      if (ids.includes(n.id)) {
        return { ...n, pos: { x: Math.round(n.pos.x / 10) * 10, y: Math.round(n.pos.y / 10) * 10 } }
      }
      return n
    })
    emit('updateNodes', newNodes)
  } else if (state.mode === 'resizeNode' && state.resizeNodeId) {
    // Snap the resized node to the 10 px grid, like node moves.
    const id = state.resizeNodeId
    const newNodes = props.nodes.map((n) => {
      if (n.id !== id || !n.data?.size) return n
      const w = Math.max(MIN_NODE_WIDTH, Math.round(n.data.size.w / 10) * 10)
      const h = Math.max(getNodeNaturalHeight(n), Math.round(n.data.size.h / 10) * 10)
      return { ...n, data: { ...n.data, size: { w, h } } }
    })
    emit('updateNodes', newNodes)
  } else if (state.mode === 'selectBox') {
    const startWorld = screenToWorld(state.startX, state.startY)
    const endWorld = screenToWorld(m.x, m.y)
    const minX = Math.min(startWorld.x, endWorld.x)
    const maxX = Math.max(startWorld.x, endWorld.x)
    const minY = Math.min(startWorld.y, endWorld.y)
    const maxY = Math.max(startWorld.y, endWorld.y)
    const boxSelected = props.nodes
      .filter((n) => {
        const h = getNodeHeight(n)
        return n.pos.x + getNodeWidth(n) >= minX && n.pos.x <= maxX && n.pos.y + h >= minY && n.pos.y <= maxY
      })
      .map((n) => n.id)
    if (boxSelected.length > 0) {
      if (e.shiftKey) {
        const current = new Set(props.selectedNodeIds || [])
        boxSelected.forEach((id) => {
          if (current.has(id)) current.delete(id)
          else current.add(id)
        })
        emit('selectNodes', Array.from(current))
      } else {
        emit('selectNodes', boxSelected)
      }
    }
  }

  emit('gestureEnd')
  state.mode = 'idle'
  state.dragNodeId = null
  state.dragNodeOrigins = null
  state.connectFrom = null
  state.connectFromField = null
  state.connectToPort = null
  state.resizeNodeId = null
  state.resizeEdge = null
  render()
}

function onWindowMouseMove(e: MouseEvent) {
  onMouseMove(e)
}

function onWindowMouseUp(e: MouseEvent) {
  window.removeEventListener('mousemove', onWindowMouseMove)
  window.removeEventListener('mouseup', onWindowMouseUp)
  onMouseUp(e)
}

function _attachGlobalListeners() {
  window.addEventListener('mousemove', onWindowMouseMove)
  window.addEventListener('mouseup', onWindowMouseUp)
}

function onWheel(e: WheelEvent) {
  const canvas = canvasRef.value!
  const rect = canvas.getBoundingClientRect()
  const mx = e.clientX - rect.left
  const my = e.clientY - rect.top

  const worldBefore = screenToWorld(mx, my)
  const zoomFactor = e.deltaY > 0 ? 0.9 : 1.1
  const newZoom = Math.max(0.2, Math.min(3, camera.value.zoom * zoomFactor))
  camera.value.zoom = newZoom
  const worldAfter = screenToWorld(mx, my)

  camera.value.x += worldAfter.x - worldBefore.x
  camera.value.y += worldAfter.y - worldBefore.y

  render()
}

function onKeyDown(e: KeyboardEvent) {
  const selection = props.selectedNodeIds || []

  if ((e.key === 'Delete' || e.key === 'Backspace') && selection.length > 0) {
    const toDelete = new Set(selection)
    const newNodes = props.nodes.filter((n) => !toDelete.has(n.id))
    const newConnections = props.connections.filter(
      (c) => !toDelete.has(c.from.node) && !toDelete.has(c.to.node),
    )
    emit('updateNodes', newNodes)
    emit('updateConnections', newConnections)
    emit('selectNodes', [])
    render()
    return
  }

  // Physical-key matching: Ctrl+C/V must work on any keyboard layout.
  if (e.code === 'KeyC' && (e.ctrlKey || e.metaKey) && selection.length > 0) {
    e.preventDefault()
    const selectedSet = new Set(selection)
    const nodesToCopy = props.nodes.filter((n) => selectedSet.has(n.id))
    const connsToCopy = props.connections.filter(
      (c) => selectedSet.has(c.from.node) && selectedSet.has(c.to.node),
    )
    clipboard.value = {
      nodes: nodesToCopy.map((n) => ({ ...n, data: { ...n.data } })),
      connections: connsToCopy.map((c) => ({ ...c, from: { ...c.from }, to: { ...c.to } })),
    }
    return
  }

  if (e.code === 'KeyV' && (e.ctrlKey || e.metaKey) && clipboard.value) {
    e.preventDefault()
    const { nodes: srcNodes, connections: srcConns } = clipboard.value
    const idMap: Record<string, string> = {}
    const pastedNodes: CanvasNode[] = []
    const now = Date.now()

    for (const n of srcNodes) {
      const newId = `n_${now}_${Math.floor(Math.random() * 100000)}`
      idMap[n.id] = newId
      pastedNodes.push({
        ...n,
        id: newId,
        pos: { x: n.pos.x + 30, y: n.pos.y + 30 },
      })
    }

    const pastedConns: CanvasConnection[] = srcConns.map((c) => ({
      id: `c_${now}_${Math.floor(Math.random() * 100000)}`,
      from: { node: idMap[c.from.node], output: c.from.output },
      to: { node: idMap[c.to.node], input: c.to.input },
    }))

    emit('updateNodes', [...props.nodes, ...pastedNodes])
    emit('updateConnections', [...props.connections, ...pastedConns])
    emit('selectNodes', pastedNodes.map((n) => n.id))
    render()
    return
  }
}

// Resize handling
function resize() {
  const canvas = canvasRef.value
  if (!canvas) return
  const parent = canvas.parentElement!
  canvas.width = parent.clientWidth
  canvas.height = parent.clientHeight
  render()
}

onMounted(() => {
  const canvas = canvasRef.value!
  ctxRef.value = canvas.getContext('2d')!
  resize()
  window.addEventListener('resize', resize)
  render()
})

onUnmounted(() => {
  window.removeEventListener('resize', resize)
})

watch(() => [props.nodes, props.connections, props.selectedNodeIds], render, { deep: true })
</script>

<style scoped>
.canvas-wrapper {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
}
.node-canvas {
  display: block;
  width: 100%;
  height: 100%;
  outline: none;
  cursor: default;
}
.node-canvas:active {
  cursor: grabbing;
}

.field-layer {
  position: absolute;
  inset: 0;
  z-index: 5;
  pointer-events: none;
}

.field-row {
  position: absolute;
  pointer-events: auto;
  display: flex;
  align-items: center;
  gap: 4px;
  box-sizing: border-box;
  padding: 0 4px;
  background: #222;
  border-radius: 3px;
  overflow: hidden;
}

.field-label {
  flex: 0 0 auto;
  max-width: 50%;
  color: #aaa;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.field-unknown {
  color: #888;
  white-space: nowrap;
}

.field-socket {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border: 2px solid #555;
  border-radius: 50%;
  box-sizing: border-box;
  cursor: pointer;
}

/* Transparent grab zone over the socket column: the 8 px socket alone is easy
   to miss, and a miss falls through to the canvas (selection box). */
.field-socket-hit {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 18px;
  cursor: pointer;
}

.overlay-hex {
  flex: 0 0 64px;
  font-size: inherit;
}

.field-socket.armed {
  background: rgba(255, 255, 255, 0.12);
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.12);
}

.overlay-input,
.overlay-select,
.overlay-checkbox,
.overlay-color,
.overlay-range {
  color-scheme: dark;
}

.overlay-input,
.overlay-select {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  background: #2a2a2a;
  border: 1px solid #3d3d3d;
  border-radius: 4px;
  color: #fff;
  padding: 0 4px;
  outline: none;
  box-sizing: border-box;
  line-height: 1;
  /* form controls don't inherit font-size by default; scale with the row */
  font-size: inherit;
}

.overlay-input:focus,
.overlay-select:focus {
  border-color: #5a5a5a;
}

.overlay-checkbox {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  accent-color: #00ff88;
  cursor: pointer;
}

.overlay-color {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  border: none;
  padding: 0;
  cursor: pointer;
  background: transparent;
}

.overlay-range {
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  cursor: pointer;
  accent-color: #00ff88;
}
</style>
