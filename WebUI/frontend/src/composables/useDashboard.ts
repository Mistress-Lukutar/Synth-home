/*
 * Canvas dashboard store: grid model, selection, edit mode and layout
 * persistence shared by DashboardPage / DashboardCanvas / PanelCard /
 * PropertiesSidebar. Layouts are stored in grid units (1 unit = GRID_PX px).
 * Panel boxes persist to `Panel.layout`; widget boxes + rotation persist to
 * the graph node `data.layout`.
 */

import { computed, reactive, readonly } from 'vue'

import * as api from '../api'
import { useHubStore } from './useHubStore'
import type { Panel } from './useHubStore'

/** Pixel size of one dashboard grid cell. */
export const GRID_PX = 10

/**
 * At or below this viewport width the view mode drops the free-form canvas
 * for a single full-width column: the same breakpoint as the app-wide mobile
 * CSS rules. The viewport is the criterion (not the canvas width) so both
 * flip together — the page padding changes at this breakpoint too.
 */
export const COMPACT_MAX_WIDTH_PX = 768

/** Axis-aligned rectangle in grid units (integers). */
export interface Box {
  x: number
  y: number
  w: number
  h: number
}

/** Widget rotation: quarter turns only, keeps hit math simple. */
export type Rotation = 0 | 90 | 180 | 270

/** Widget rectangle + rotation, stored in graph node `data.layout`. */
export interface WidgetLayout extends Box {
  rot: Rotation
}

export const PANEL_DEFAULT_W = 40
export const PANEL_DEFAULT_H = 24
export const PANEL_MIN_W = 10
export const PANEL_MIN_H = 8
export const WIDGET_MIN_W = 4
export const WIDGET_MIN_H = 3

/** Payload emitted by the add-panel modal. */
export interface PanelCreatePayload {
  name: string
  panelType: 'graph' | 'devices'
  box: Box
  /** Devices panels only: the selected device ieee (name = device name). */
  deviceIeee?: string
}

export type Selection =
  | { kind: 'panel'; panelId: number }
  | { kind: 'widget'; panelId: number; nodeId: string }
  | null

interface DashboardState {
  editMode: boolean
  selection: Selection
  /** Panel whose node graph editor modal is open (null = closed). */
  editingPanelId: number | null
  /** Measured canvas width in px (set by DashboardCanvas ResizeObserver). */
  canvasWidthPx: number
  /** Session-local panel layout overrides (grid units), keyed by panel id. */
  layoutOverrides: Record<number, Box>
  /** Bumped after every graph save; PanelCards reload on change. */
  graphTick: number
  /** Scene camera: pan offset in px + zoom factor (DashboardCanvas). */
  camera: { x: number; y: number; zoom: number }
  /** True while the viewport is no wider than the compact breakpoint. */
  narrowViewport: boolean
}

/* Pure browser app, so window access at module level is fine (same as the
 * hash route in useRoute). */
const compactQuery = window.matchMedia(`(max-width: ${COMPACT_MAX_WIDTH_PX}px)`)

const hub = useHubStore()

const state = reactive<DashboardState>({
  editMode: false,
  selection: null,
  editingPanelId: null,
  canvasWidthPx: 0,
  layoutOverrides: {},
  graphTick: 0,
  camera: { x: 0, y: 0, zoom: 1 },
  narrowViewport: compactQuery.matches,
})

compactQuery.addEventListener('change', (e) => {
  state.narrowViewport = e.matches
})

/* ---- geometry helpers ---- */

function isBox(v: unknown): v is Box {
  if (typeof v !== 'object' || v === null) return false
  const b = v as Record<string, unknown>
  return ['x', 'y', 'w', 'h'].every((k) => Number.isInteger(b[k]) && (b[k] as number) >= 0)
}

/** Round to integers, clamp position to >= 0 and size to the minimums. */
export function clampBox(b: Box, minW: number, minH: number): Box {
  return {
    x: Math.max(0, Math.round(b.x)),
    y: Math.max(0, Math.round(b.y)),
    w: Math.max(minW, Math.round(b.w)),
    h: Math.max(minH, Math.round(b.h)),
  }
}

function overlaps(a: Box, b: Box): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y
}

const sortedPanels = computed<Panel[]>(() =>
  [...hub.state.panels].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id),
)

/** Deterministic fallback slot for panels without a usable layout. */
function autoPlace(index: number): Box {
  const cols = 3
  const i = Math.max(0, index)
  return {
    x: 2 + (i % cols) * (PANEL_DEFAULT_W + 4),
    y: 2 + Math.floor(i / cols) * (PANEL_DEFAULT_H + 4),
    w: PANEL_DEFAULT_W,
    h: PANEL_DEFAULT_H,
  }
}

/** Session override, then valid persisted layout, then auto-placement. */
function boxOf(panel: Panel): Box {
  const override = state.layoutOverrides[panel.id]
  if (override) return override
  const idx = sortedPanels.value.findIndex((p) => p.id === panel.id)
  const l = panel.layout
  if (isBox(l) && l.w >= PANEL_MIN_W && l.h >= PANEL_MIN_H) {
    return clampBox(l, PANEL_MIN_W, PANEL_MIN_H)
  }
  return autoPlace(idx)
}

function currentBoxes(): Box[] {
  return sortedPanels.value.map((p) => boxOf(p))
}

/** First free 40x24 slot scanning rows left-to-right; stacks below if full. */
function findFreeSlot(): Box {
  const boxes = currentBoxes()
  const maxX = Math.max(
    PANEL_DEFAULT_W + 4,
    Math.floor((state.canvasWidthPx || 1200) / GRID_PX) - 2,
  )
  for (let y = 2; y < 4096; y += PANEL_DEFAULT_H + 2) {
    for (let x = 2; x + PANEL_DEFAULT_W <= maxX; x += PANEL_DEFAULT_W + 2) {
      const cand: Box = { x, y, w: PANEL_DEFAULT_W, h: PANEL_DEFAULT_H }
      if (!boxes.some((b) => overlaps(b, cand))) return cand
    }
  }
  const bottom = boxes.reduce((m, b) => Math.max(m, b.y + b.h), 2)
  return { x: 2, y: bottom + 2, w: PANEL_DEFAULT_W, h: PANEL_DEFAULT_H }
}

const canvasHeightPx = computed(() => {
  const bottom = currentBoxes().reduce((m, b) => Math.max(m, b.y + b.h), 0)
  return Math.max(480, bottom * GRID_PX + 40)
})

/* ---- compact view ----
 * A narrow viewport cannot show authored pixel boxes at 1:1, so view mode
 * stacks the panels in one full-width column and PanelCard re-flows the
 * widgets inside each one. Edit mode always shows the authored canvas. */

/** True in view mode while the viewport is no wider than the breakpoint. */
const compact = computed(() => !state.editMode && state.narrowViewport)

/** Panels in reading order: top-to-bottom, then left-to-right. */
const stackedPanels = computed<Panel[]>(() =>
  sortedPanels.value
    .map((p) => ({ p, b: boxOf(p) }))
    .sort((a, b) => a.b.y - b.b.y || a.b.x - b.b.x || a.p.id - b.p.id)
    .map((e) => e.p),
)

/** Panels in the order the canvas renders them. */
const displayPanels = computed<Panel[]>(() =>
  compact.value ? stackedPanels.value : sortedPanels.value,
)

/* ---- graph node patches ---- */

async function patchGraphNode(
  panelId: number,
  nodeId: string,
  apply: (data: Record<string, any>) => void,
): Promise<void> {
  const g = await api.getGraph(panelId)
  const nodes: any[] = g.nodes || []
  const node = nodes.find((n) => n.id === nodeId)
  if (!node) return
  node.data = { ...(node.data || {}) }
  apply(node.data)
  await api.saveGraph(panelId, { nodes, connections: g.connections || [] })
  state.graphTick += 1
}

/* ---- undo/redo history (layout gestures) ---- */

/** One recorded layout change: widget box or panel box, before vs after. */
type LayoutCommand =
  | {
      kind: 'widget'
      panelId: number
      nodeId: string
      before: WidgetLayout | null
      after: WidgetLayout | null
    }
  | { kind: 'panel'; panelId: number; before: Box; after: Box }

interface LayoutCommandOptions {
  /** False while replaying undo/redo so the replay is not recorded again. */
  record?: boolean
  /** Pre-gesture value; captured from storage when omitted. */
  before?: Box | WidgetLayout | null
}

const past: LayoutCommand[] = []
const future: LayoutCommand[] = []
const HISTORY_LIMIT = 100

function recordCommand(cmd: LayoutCommand): void {
  past.push(cmd)
  if (past.length > HISTORY_LIMIT) past.shift()
  future.length = 0
}

/** Persist a widget layout (grid units + quarter-turn rotation). */
async function setWidgetLayout(
  panelId: number,
  nodeId: string,
  layout: WidgetLayout | null,
  opts: LayoutCommandOptions = {},
): Promise<void> {
  let before: WidgetLayout | null = (opts.before as WidgetLayout | null | undefined) ?? null
  await patchGraphNode(panelId, nodeId, (data) => {
    if (opts.before === undefined) before = (data.layout as WidgetLayout | undefined) ?? null
    data.layout = layout
  })
  if (opts.record !== false) {
    recordCommand({ kind: 'widget', panelId, nodeId, before, after: layout })
  }
}

/** Merge arbitrary fields into a widget node's `data` (properties panel). */
async function setWidgetData(
  panelId: number,
  nodeId: string,
  patchData: Record<string, any>,
): Promise<void> {
  await patchGraphNode(panelId, nodeId, (data) => Object.assign(data, patchData))
}

/* ---- panel CRUD ---- */

/**
 * Create a panel and select it; returns its id. Without an explicit box the
 * first free slot is used; the add-panel modal passes its chosen geometry.
 */
async function createPanel(
  name: string,
  panelType: 'graph' | 'devices' = 'graph',
  box?: Box,
  deviceIeee?: string,
): Promise<number | null> {
  const slot = box ? clampBox(box, PANEL_MIN_W, PANEL_MIN_H) : findFreeSlot()
  const created = await api.createPanel({
    name,
    is_enabled: true,
    sort_order: sortedPanels.value.length,
    layout: { ...slot },
    panel_type: panelType,
    device_ieee: deviceIeee ?? null,
  })
  await hub.loadPanels()
  const id: number | null = created?.id ?? null
  if (id !== null) select({ kind: 'panel', panelId: id })
  return id
}

async function deletePanel(panelId: number): Promise<void> {
  await api.deletePanel(panelId)
  delete state.layoutOverrides[panelId]
  const sel = state.selection
  if (sel && sel.panelId === panelId) state.selection = null
  if (state.editingPanelId === panelId) state.editingPanelId = null
  await hub.loadPanels()
}

async function patchPanel(panelId: number, data: Partial<Panel>): Promise<void> {
  await api.updatePanel(panelId, data)
  await hub.loadPanels()
}

/** Local-only preview during a drag/resize gesture (no API call). */
function previewPanelLayout(panelId: number, box: Box): Box {
  const clamped = clampBox(box, PANEL_MIN_W, PANEL_MIN_H)
  state.layoutOverrides[panelId] = clamped
  return clamped
}

/** Preview + persist one finished gesture. */
async function commitPanelLayout(
  panelId: number,
  box: Box,
  opts: LayoutCommandOptions = {},
): Promise<void> {
  const clamped = clampBox(box, PANEL_MIN_W, PANEL_MIN_H)
  const panel = sortedPanels.value.find((p) => p.id === panelId)
  // During a drag the override already holds the previewed box, so the
  // pre-gesture value must come from the caller (gesture start box).
  const before: Box =
    opts.before !== undefined ? (opts.before as Box) : panel ? boxOf(panel) : clamped
  state.layoutOverrides[panelId] = clamped
  await api.updatePanel(panelId, { layout: { ...clamped } })
  if (opts.record !== false) {
    recordCommand({ kind: 'panel', panelId, before, after: clamped })
  }
}

/** Undo the last recorded layout change; false when nothing to undo. */
async function undo(): Promise<boolean> {
  const cmd = past.pop()
  if (!cmd) return false
  future.push(cmd)
  if (cmd.kind === 'widget') {
    await setWidgetLayout(cmd.panelId, cmd.nodeId, cmd.before, { record: false })
  } else if (sortedPanels.value.some((p) => p.id === cmd.panelId)) {
    await commitPanelLayout(cmd.panelId, cmd.before, { record: false })
  }
  return true
}

/** Redo the last undone layout change; false when nothing to redo. */
async function redo(): Promise<boolean> {
  const cmd = future.pop()
  if (!cmd) return false
  past.push(cmd)
  if (cmd.kind === 'widget') {
    await setWidgetLayout(cmd.panelId, cmd.nodeId, cmd.after, { record: false })
  } else if (sortedPanels.value.some((p) => p.id === cmd.panelId)) {
    await commitPanelLayout(cmd.panelId, cmd.after, { record: false })
  }
  return true
}

/** Move a panel to the top of the z-order (max sort_order + 1). */
async function bringToFront(panelId: number): Promise<void> {
  const max = sortedPanels.value.reduce((m, p) => Math.max(m, p.sort_order), 0)
  await patchPanel(panelId, { sort_order: max + 1 })
}

/* ---- selection / mode ---- */

function select(sel: Selection): void {
  state.selection = sel
}

function clearSelection(): void {
  state.selection = null
}

function setEditMode(v: boolean): void {
  state.editMode = v
  if (!v) state.selection = null
  // The camera is an editing aid: leaving edit mode must not carry a
  // zoomed/panned scene into view mode (and entering starts fresh).
  state.camera = { x: 0, y: 0, zoom: 1 }
}

function toggleEditMode(): void {
  setEditMode(!state.editMode)
}

/** Open (or close, with null) the node graph editor modal. */
function requestEditGraph(panelId: number | null): void {
  state.editingPanelId = panelId
}

function setCanvasWidth(px: number): void {
  state.canvasWidthPx = px
}

/** Merge camera pan/zoom changes (DashboardCanvas gestures). */
function setCamera(patch: Partial<{ x: number; y: number; zoom: number }>): void {
  state.camera = { ...state.camera, ...patch }
}

/** Bump graphTick after a save that bypassed patchGraphNode (NodeEditor). */
function bumpGraphTick(): void {
  state.graphTick += 1
}

export function useDashboard() {
  // reactive() unwraps the nested computed refs (sortedPanels, canvasHeightPx)
  // so templates can use them without `.value`; readonly state stays readonly.
  return reactive({
    state: readonly(state),
    sortedPanels,
    canvasHeightPx,
    compact,
    displayPanels,
    boxOf,
    freeSlot: findFreeSlot,
    createPanel,
    deletePanel,
    patchPanel,
    previewPanelLayout,
    commitPanelLayout,
    bringToFront,
    undo,
    redo,
    setWidgetLayout,
    setWidgetData,
    select,
    clearSelection,
    setEditMode,
    toggleEditMode,
    requestEditGraph,
    setCanvasWidth,
    setCamera,
    bumpGraphTick,
  })
}