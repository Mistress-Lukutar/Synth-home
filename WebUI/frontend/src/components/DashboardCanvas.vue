<template>
  <div
    ref="rootEl"
    class="canvas"
    :class="{ editing: dash.state.editMode, compact: dash.compact }"
    :style="viewportStyle"
    @pointerdown="onCanvasPointerDown"
    @pointermove="onCanvasPointerMove"
    @pointerup="onCanvasPointerUp"
    @wheel="onWheel"
  >
    <div class="canvas-scene" :style="sceneStyle">
      <div
        v-for="p in dash.displayPanels"
        :key="p.id"
        class="panel-slot"
        :class="{
          selected: isSelected(p.id),
          related: isRelated(p.id),
          disabled: !p.is_enabled,
          interactive: dash.state.editMode,
          compact: dash.compact,
        }"
        :style="slotStyle(p)"
        @pointerdown="onSlotPointerDown($event, p)"
        @pointermove="onSlotPointerMove"
        @pointerup="onSlotPointerUp"
      >
        <PanelCard
          class="slot-card"
          :panel="p"
          :edit-mode="dash.state.editMode"
          :selected-node-id="selectedNodeIdFor(p.id)"
          :flow="dash.compact"
          @update="(id, data) => onUpdatePanel(id, data)"
          @select-widget="(nid) => onSelectWidget(p.id, nid)"
          @widget-layout="(nid, layout) => onWidgetLayout(p.id, nid, layout)"
        />
        <template v-if="dash.state.editMode && isSelected(p.id)">
          <div
            v-for="h in HANDLE_IDS"
            :key="h"
            class="resize-handle"
            :style="handleStyle(h)"
            @pointerdown="onHandlePointerDown($event, p, h)"
            @pointermove="onHandlePointerMove"
            @pointerup="onHandlePointerUp"
          />
        </template>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useDashboard, GRID_PX } from '../composables/useDashboard'
import type { Box, WidgetLayout } from '../composables/useDashboard'
import { useHubStore } from '../composables/useHubStore'
import type { Panel } from '../composables/useHubStore'
import PanelCard from './PanelCard.vue'
import { resizeByHandle } from './dashboard/geometry'
import type { HandleId } from './dashboard/geometry'

const dash = useDashboard()
const store = useHubStore()

const HANDLE_IDS: HandleId[] = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']

const rootEl = ref<HTMLDivElement | null>(null)
let resizeObserver: ResizeObserver | null = null

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeyDown)
  if (!rootEl.value) return
  resizeObserver = new ResizeObserver((entries) => {
    for (const entry of entries) {
      dash.setCanvasWidth(entry.contentRect.width)
    }
  })
  resizeObserver.observe(rootEl.value)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeyDown)
  resizeObserver?.disconnect()
  resizeObserver = null
})

/* ---- selection helpers ---- */

function isSelected(panelId: number): boolean {
  const s = dash.state.selection
  return s !== null && s.kind === 'panel' && s.panelId === panelId
}

function isRelated(panelId: number): boolean {
  const s = dash.state.selection
  return s !== null && s.kind === 'widget' && s.panelId === panelId
}

function selectedNodeIdFor(panelId: number): string | null {
  const s = dash.state.selection
  return s !== null && s.kind === 'widget' && s.panelId === panelId ? s.nodeId : null
}

/* ---- geometry / styling ---- */

function slotStyle(p: Panel): Record<string, string> {
  // Compact view: slots are laid out in normal flow, one full-width column.
  if (dash.compact) return {}
  const b = dash.boxOf(p)
  return {
    left: b.x * GRID_PX + 'px',
    top: b.y * GRID_PX + 'px',
    width: b.w * GRID_PX + 'px',
    height: b.h * GRID_PX + 'px',
  }
}

interface HandlePlacement {
  left: string
  top: string
  cursor: string
}

const HANDLE_PLACEMENT: Record<HandleId, HandlePlacement> = {
  n: { left: '50%', top: '0', cursor: 'ns-resize' },
  s: { left: '50%', top: '100%', cursor: 'ns-resize' },
  e: { left: '100%', top: '50%', cursor: 'ew-resize' },
  w: { left: '0', top: '50%', cursor: 'ew-resize' },
  ne: { left: '100%', top: '0', cursor: 'nesw-resize' },
  nw: { left: '0', top: '0', cursor: 'nwse-resize' },
  se: { left: '100%', top: '100%', cursor: 'nwse-resize' },
  sw: { left: '0', top: '100%', cursor: 'nesw-resize' },
}

function handleStyle(h: HandleId): Record<string, string> {
  const pl = HANDLE_PLACEMENT[h]
  return { left: pl.left, top: pl.top, cursor: pl.cursor }
}

/* ---- PanelCard events ---- */

function onSelectWidget(panelId: number, nodeId: string | null): void {
  if (nodeId) dash.select({ kind: 'widget', panelId, nodeId })
  else dash.clearSelection()
}

async function onUpdatePanel(panelId: number, data: Partial<Panel>): Promise<void> {
  try {
    await dash.patchPanel(panelId, data)
  } catch (e: any) {
    store.logEvent('Update panel error: ' + e.message)
  }
}

async function onWidgetLayout(
  panelId: number,
  nodeId: string,
  layout: WidgetLayout,
): Promise<void> {
  try {
    await dash.setWidgetLayout(panelId, nodeId, layout)
  } catch (e: any) {
    store.logEvent('Widget layout error: ' + e.message)
  }
}

/* ---- pointer gestures (edit mode only) ---- */

interface Gesture {
  panel: Panel
  /** Box captured at pointerdown (grid units). */
  start: Box
  startX: number
  startY: number
  /** Element that received pointerdown (pointer capture target). */
  el: HTMLElement
}

let moveGesture: Gesture | null = null
let resizeGesture: (Gesture & { handle: HandleId }) | null = null

/* ---- scene camera (pan/zoom) ----
 * The scene is a transformed layer inside the viewport; the viewport keeps
 * its size, the grid background follows the camera so it pans/zooms with it.
 * Pan and zoom are edit-mode gestures only: left-drag on the background
 * pans (a click without movement still clears the selection), middle-drag
 * pans too, the wheel zooms around the cursor. View mode stays static. */

const ZOOM_MIN = 0.2
const ZOOM_MAX = 3

const viewportStyle = computed(() => {
  // The compact column has no camera and is as tall as its panels.
  if (dash.compact) return { height: 'auto' }
  const { x, y, zoom: z } = dash.state.camera
  return {
    height: dash.canvasHeightPx + 'px',
    backgroundPosition: `${x}px ${y}px`,
    backgroundSize: `${10 * z}px ${10 * z}px, ${10 * z}px ${10 * z}px, ${100 * z}px ${100 * z}px, ${100 * z}px ${100 * z}px`,
  }
})

const sceneStyle = computed(() => {
  if (dash.compact) return undefined
  const { x, y, zoom: z } = dash.state.camera
  return { transform: `translate(${x}px, ${y}px) scale(${z})` }
})

function onWheel(e: WheelEvent): void {
  // Zoom is an edit-mode gesture; view mode stays static and leaves the
  // wheel to the browser (page scroll, horizontal scene scrollbar).
  if (!dash.state.editMode) return
  e.preventDefault()
  const rect = rootEl.value?.getBoundingClientRect()
  if (!rect) return
  const cx = e.clientX - rect.left
  const cy = e.clientY - rect.top
  const cam = dash.state.camera
  const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1
  const next = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, cam.zoom * factor))
  if (next === cam.zoom) return
  // Keep the world point under the cursor fixed while zooming.
  const wx = (cx - cam.x) / cam.zoom
  const wy = (cy - cam.y) / cam.zoom
  dash.setCamera({ zoom: next, x: cx - wx * next, y: cy - wy * next })
}

interface PanGesture {
  startX: number
  startY: number
  camX: number
  camY: number
  moved: boolean
}

let panGesture: PanGesture | null = null

function onCanvasPointerDown(e: PointerEvent): void {
  // Only fires for presses on the canvas background: slots and handles
  // stop propagation of their own pointerdowns. Panning is an edit-mode
  // gesture only — view mode stays static (zoom still works everywhere).
  if (!dash.state.editMode) return
  const pan = e.button === 0 || e.button === 1
  if (!pan) return
  e.preventDefault()
  panGesture = {
    startX: e.clientX,
    startY: e.clientY,
    camX: dash.state.camera.x,
    camY: dash.state.camera.y,
    moved: false,
  }
  try {
    rootEl.value?.setPointerCapture(e.pointerId)
  } catch {
    // synthetic pointers cannot be captured
  }
}

function onCanvasPointerMove(e: PointerEvent): void {
  const g = panGesture
  if (!g) return
  const dx = e.clientX - g.startX
  const dy = e.clientY - g.startY
  if (Math.abs(dx) > 2 || Math.abs(dy) > 2) g.moved = true
  dash.setCamera({ x: g.camX + dx, y: g.camY + dy })
}

function onCanvasPointerUp(e: PointerEvent): void {
  const g = panGesture
  if (!g) return
  panGesture = null
  try {
    rootEl.value?.releasePointerCapture(e.pointerId)
  } catch {
    // synthetic pointers may not have a capture to release
  }
  // A left press that never moved is a background click: clear selection.
  if (!g.moved && dash.state.editMode && e.button === 0) dash.clearSelection()
}

/* ---- undo/redo shortcuts ---- */

function isTypingTarget(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null
  return !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)
}

function onGlobalKeyDown(e: KeyboardEvent): void {
  if (isTypingTarget(e.target)) return
  // While the node graph editor modal is open it owns ctrl+z/y; running the
  // scene history at the same time would undo both layers at once.
  if (dash.state.editingPanelId !== null) return
  if (!(e.ctrlKey || e.metaKey)) return
  // Match on physical keys (e.code) so shortcuts work on any keyboard
  // layout — e.key depends on the active language.
  if (e.code === 'KeyZ' && !e.shiftKey) {
    e.preventDefault()
    void dash.undo()
  } else if (e.code === 'KeyY' || (e.code === 'KeyZ' && e.shiftKey)) {
    e.preventDefault()
    void dash.redo()
  }
}

function gridDelta(e: PointerEvent, g: Gesture): { dxU: number; dyU: number } {
  // Screen deltas map to grid units through the scene zoom.
  const z = dash.state.camera.zoom
  return {
    dxU: Math.round((e.clientX - g.startX) / (GRID_PX * z)),
    dyU: Math.round((e.clientY - g.startY) / (GRID_PX * z)),
  }
}

function onSlotPointerDown(e: PointerEvent, p: Panel): void {
  if (!dash.state.editMode || e.button !== 0) return
  e.stopPropagation()
  e.preventDefault()
  dash.select({ kind: 'panel', panelId: p.id })
  const el = e.currentTarget as HTMLElement
  try {
    el.setPointerCapture(e.pointerId)
  } catch {
    // synthetic pointers cannot be captured
  }
  moveGesture = { panel: p, start: dash.boxOf(p), startX: e.clientX, startY: e.clientY, el }
}

function onSlotPointerMove(e: PointerEvent): void {
  const g = moveGesture
  if (!g) return
  const { dxU, dyU } = gridDelta(e, g)
  dash.previewPanelLayout(g.panel.id, {
    x: g.start.x + dxU,
    y: g.start.y + dyU,
    w: g.start.w,
    h: g.start.h,
  })
}

async function onSlotPointerUp(e: PointerEvent): Promise<void> {
  const g = moveGesture
  if (!g) return
  moveGesture = null
  try {
    g.el.releasePointerCapture(e.pointerId)
  } catch {
    // synthetic pointers may not have a capture to release
  }
  try {
    // boxOf reflects the last preview (clamped override) if one happened;
    // g.start is the pre-gesture box recorded for undo.
    await dash.commitPanelLayout(g.panel.id, dash.boxOf(g.panel), { before: g.start })
  } catch (err: any) {
    store.logEvent('Move panel error: ' + err.message)
    await store.loadPanels()
  }
}

function onHandlePointerDown(e: PointerEvent, p: Panel, handle: HandleId): void {
  if (!dash.state.editMode || e.button !== 0) return
  e.stopPropagation()
  e.preventDefault()
  const el = e.currentTarget as HTMLElement
  try {
    el.setPointerCapture(e.pointerId)
  } catch {
    // synthetic pointers cannot be captured
  }
  resizeGesture = { panel: p, handle, start: dash.boxOf(p), startX: e.clientX, startY: e.clientY, el }
}

function onHandlePointerMove(e: PointerEvent): void {
  const g = resizeGesture
  if (!g) return
  const { dxU, dyU } = gridDelta(e, g)
  dash.previewPanelLayout(g.panel.id, resizeByHandle(g.start, g.handle, dxU, dyU))
}

async function onHandlePointerUp(e: PointerEvent): Promise<void> {
  const g = resizeGesture
  if (!g) return
  resizeGesture = null
  try {
    g.el.releasePointerCapture(e.pointerId)
  } catch {
    // synthetic pointers may not have a capture to release
  }
  try {
    await dash.commitPanelLayout(g.panel.id, dash.boxOf(g.panel))
  } catch (err: any) {
    store.logEvent('Resize panel error: ' + err.message)
    await store.loadPanels()
  }
}
</script>

<style scoped>
.canvas {
  position: relative;
  width: 100%;
  overflow: hidden;
}

/* View mode keeps the scene at 1:1: a scene wider than the canvas gets a
 * horizontal scrollbar instead of being clipped. Edit mode pans through the
 * camera and keeps clipping. */
.canvas:not(.editing) {
  overflow-x: auto;
  overflow-y: hidden;
}

/* Camera-transformed scene layer; slots position against it. */
.canvas-scene {
  position: absolute;
  inset: 0;
  transform-origin: 0 0;
}

/* Compact view: a plain column. Slots flow in reading order at full width
 * and size their own height; there is no camera. */
.canvas.compact .canvas-scene {
  position: static;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.panel-slot.compact {
  position: relative;
  width: 100%;
}
.panel-slot.compact > .slot-card {
  height: auto;
}

/* Edit mode: the touch drag must reach the pan/move/resize gestures instead
 * of being taken over by page scrolling. */
.canvas.editing {
  touch-action: none;
}

/* Edit-mode grid: minor lines every 10px, major every 100px. */
.canvas.editing {
  background-image:
    linear-gradient(to right, rgba(255, 255, 255, 0.05) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(255, 255, 255, 0.05) 1px, transparent 1px),
    linear-gradient(to right, rgba(255, 255, 255, 0.09) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(255, 255, 255, 0.09) 1px, transparent 1px);
  background-size: 10px 10px, 10px 10px, 100px 100px, 100px 100px;
}

.panel-slot {
  position: absolute;
}
.panel-slot.interactive {
  cursor: move;
  user-select: none;
}
.panel-slot.selected {
  outline: 2px solid #00ff88;
}
.panel-slot.related {
  outline: 1px solid rgba(0, 255, 136, 0.4);
}
.panel-slot.disabled {
  opacity: 0.5;
}

/* PanelCard fills its slot (class falls through to the child root). */
.panel-slot > .slot-card {
  width: 100%;
  height: 100%;
}

.resize-handle {
  position: absolute;
  width: 10px;
  height: 10px;
  transform: translate(-50%, -50%);
  background: #00ff88;
  border-radius: 2px;
  z-index: 20;
}

/* Touch screens need a bigger grab area than the pointer-sized handles. */
@media (max-width: 768px) {
  .resize-handle {
    width: 18px;
    height: 18px;
  }
}
</style>