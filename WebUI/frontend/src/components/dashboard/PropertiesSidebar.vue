<template>
  <aside class="props-sidebar" :class="{ collapsed }">
    <!-- Narrow screens: the sidebar is a fixed bottom sheet; this toggles it. -->
    <button
      class="props-toggle"
      type="button"
      :aria-expanded="!collapsed"
      @click="collapsed = !collapsed"
    >
      <span>Properties</span>
      <span class="props-toggle-chevron" :class="{ collapsed }">▾</span>
    </button>

    <!-- ================= Panel selection ================= -->
    <template v-if="panelSel">
      <div class="props-title">Panel</div>
      <span class="type-badge">{{ panelSel.panel_type }}</span>
      <label class="field">
        <span>Name</span>
        <input
          type="text"
          :value="panelSel.name"
          @keydown.enter="onNameEnter"
          @blur="onNameBlur"
        />
      </label>
      <label class="check">
        <input type="checkbox" :checked="panelSel.is_enabled" @change="onEnabledChange" />
        <span>Enabled</span>
      </label>
      <div class="props-title">Layout</div>
      <div class="grid2">
        <label class="field">
          <span>X</span>
          <input type="number" min="0" :value="panelBox?.x ?? 0" @change="onPanelBoxField('x', $event)" />
        </label>
        <label class="field">
          <span>Y</span>
          <input type="number" min="0" :value="panelBox?.y ?? 0" @change="onPanelBoxField('y', $event)" />
        </label>
        <label class="field">
          <span>W</span>
          <input type="number" :min="PANEL_MIN_W" :value="panelBox?.w ?? 0" @change="onPanelBoxField('w', $event)" />
        </label>
        <label class="field">
          <span>H</span>
          <input type="number" :min="PANEL_MIN_H" :value="panelBox?.h ?? 0" @change="onPanelBoxField('h', $event)" />
        </label>
      </div>
      <div class="btn-row">
        <button class="btn btn-secondary btn-small" @click="onBringToFront">Bring to front</button>
        <!-- Device panels render the device grid; they have no graph to edit. -->
        <button
          v-if="panelSel.panel_type !== 'devices'"
          class="btn btn-secondary btn-small"
          @click="onEditGraph"
        >
          Edit graph…
        </button>
        <button class="btn btn-small btn-danger" @click="onDeletePanel">Delete panel</button>
      </div>
    </template>

    <!-- ================= Widget selection ================= -->
    <template v-else-if="widgetSel">
      <div class="props-title">Widget</div>
      <span class="type-badge">{{ widgetSel.type }}</span>

      <label class="field">
        <span>Label</span>
        <input type="text" :value="widgetSel.data.label || ''" @change="onWidgetLabel" />
      </label>

      <div class="props-title">Layout</div>
      <div class="grid2">
        <label class="field">
          <span>X</span>
          <input type="number" :value="widgetLayout?.x ?? 0" @change="onWidgetLayoutField('x', $event)" />
        </label>
        <label class="field">
          <span>Y</span>
          <input type="number" :value="widgetLayout?.y ?? 0" @change="onWidgetLayoutField('y', $event)" />
        </label>
        <label class="field">
          <span>W</span>
          <input type="number" :value="widgetLayout?.w ?? 0" @change="onWidgetLayoutField('w', $event)" />
        </label>
        <label class="field">
          <span>H</span>
          <input type="number" :value="widgetLayout?.h ?? 0" @change="onWidgetLayoutField('h', $event)" />
        </label>
      </div>
      <div class="rot-row">
        <button
          v-for="r in ROTATIONS"
          :key="r"
          class="btn btn-secondary btn-small rot-btn"
          :class="{ active: widgetLayout !== null && widgetLayout.rot === r }"
          @click="setWidgetRotation(r)"
        >
          {{ r }}°
        </button>
      </div>

      <!-- Type-specific fields -->
      <template v-if="widgetSel.type === 'panel_int_input'">
        <div class="props-title">Range</div>
        <div class="grid2">
          <label class="field">
            <span>Min</span>
            <input type="number" :value="widgetSel.data.min ?? 0" @change="onIntInputField('min', $event)" />
          </label>
          <label class="field">
            <span>Max</span>
            <input type="number" :value="widgetSel.data.max ?? 255" @change="onIntInputField('max', $event)" />
          </label>
        </div>
      </template>
      <template v-else-if="widgetSel.type === 'panel_button_input'">
        <div class="props-title">Button</div>
        <label class="field">
          <span>Color</span>
          <select :value="widgetSel.data.color || 'primary'" @change="onButtonColor">
            <option value="primary">primary</option>
            <option value="secondary">secondary</option>
            <option value="danger">danger</option>
            <option value="warning">warning</option>
            <option value="info">info</option>
            <option value="custom">custom</option>
          </select>
        </label>
        <label v-if="widgetSel.data.color === 'custom'" class="field">
          <span>Custom color</span>
          <input type="color" :value="widgetSel.data.custom_color || '#00ff88'" @change="onButtonCustomColor" />
        </label>
      </template>
      <template v-else-if="widgetSel.type === 'panel_float_output'">
        <div class="props-title">Output</div>
        <div class="grid2">
          <label class="field">
            <span>Decimals</span>
            <input type="number" min="0" max="4" :value="widgetSel.data.decimals ?? 1" @change="onDecimals" />
          </label>
          <label class="field">
            <span>Unit</span>
            <input type="text" :value="widgetSel.data.unit || ''" @change="onUnit" />
          </label>
        </div>
      </template>
      <template v-else-if="widgetSel.type === 'panel_chart'">
        <div class="props-title">Chart source</div>
        <label class="field">
          <span>Device IEEE</span>
          <input type="text" :value="widgetSel.data.device || ''" @change="onChartField('device', $event)" />
        </label>
        <label class="field">
          <span>Key</span>
          <input type="text" :value="widgetSel.data.key || ''" @change="onChartField('key', $event)" />
        </label>
        <label class="field">
          <span>Window, minutes</span>
          <input type="number" min="1" :value="widgetSel.data.window_minutes ?? 60" @change="onChartField('window_minutes', $event)" />
        </label>
      </template>
    </template>
    <div v-else-if="sel && sel.kind === 'widget'" class="props-empty">Loading…</div>
    <div v-else class="props-empty">Select a panel or widget on the canvas.</div>
  </aside>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import * as api from '../../api'
import { useDashboard, PANEL_MIN_W, PANEL_MIN_H } from '../../composables/useDashboard'
import type { Box, Rotation, WidgetLayout } from '../../composables/useDashboard'
import { useHubStore } from '../../composables/useHubStore'
import type { Panel } from '../../composables/useHubStore'

interface GraphNode {
  id: string
  type: string
  data: Record<string, any>
}

const ROTATIONS: Rotation[] = [0, 90, 180, 270]

/** Default widget sizes (grid units) — mirrors PanelCard's fallback table. */
const DEFAULT_WIDGET_SIZE: Record<string, { w: number; h: number }> = {
  panel_switch_input: { w: 16, h: 4 },
  panel_int_input: { w: 28, h: 4 },
  panel_button_input: { w: 16, h: 5 },
  panel_int_output: { w: 22, h: 4 },
  panel_text_output: { w: 22, h: 4 },
  panel_float_output: { w: 22, h: 4 },
  panel_chart: { w: 36, h: 18 },
}

const dash = useDashboard()
const hub = useHubStore()
const sel = computed(() => dash.state.selection)
/** Graph nodes of the selected widget's panel (fetched on selection). */
const nodes = ref<GraphNode[]>([])
/** Editable layout draft for the selected widget. */
const widgetLayout = ref<WidgetLayout | null>(null)

const panelSel = computed(() => {
  const s = sel.value
  if (!s || s.kind !== 'panel') return null
  return dash.sortedPanels.find((p) => p.id === s.panelId) ?? null
})

const panelBox = computed<Box | null>(() => {
  const p = panelSel.value
  return p ? dash.boxOf(p) : null
})

const widgetSel = computed(() => {
  const s = sel.value
  if (!s || s.kind !== 'widget') return null
  return nodes.value.find((n) => n.id === s.nodeId) ?? null
})

async function loadNodes(panelId: number): Promise<void> {
  try {
    const g = await api.getGraph(panelId)
    nodes.value = g.nodes || []
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

watch(
  sel,
  async (s) => {
    if (!s || s.kind !== 'widget') {
      nodes.value = []
      return
    }
    await loadNodes(s.panelId)
  },
  { immediate: true },
)

/* Canvas-side edits (widget resize) persist through the store and bump
 * graphTick; refresh the fetched nodes and the layout draft so the form
 * never shows stale values. */
watch(() => dash.state.graphTick, async () => {
  const s = sel.value
  if (!s || s.kind !== 'widget') return
  await loadNodes(s.panelId)
  const n = widgetSel.value
  if (n) widgetLayout.value = currentWidgetLayout(n)
})

function isWidgetLayout(v: unknown): v is WidgetLayout {
  if (typeof v !== 'object' || v === null) return false
  const l = v as Record<string, unknown>
  const boxOk = ['x', 'y', 'w', 'h'].every((k) => Number.isInteger(l[k]) && (l[k] as number) >= 0)
  return boxOk && [0, 90, 180, 270].includes(l.rot as number)
}

function currentWidgetLayout(n: GraphNode): WidgetLayout {
  const l = n.data?.layout
  if (isWidgetLayout(l)) return { x: l.x, y: l.y, w: l.w, h: l.h, rot: l.rot }
  const d = DEFAULT_WIDGET_SIZE[n.type] ?? { w: 22, h: 4 }
  return { x: 2, y: 2, w: d.w, h: d.h, rot: 0 }
}

watch(
  widgetSel,
  (n) => {
    widgetLayout.value = n ? currentWidgetLayout(n) : null
  },
  { immediate: true },
)

/* ---- narrow screens ----
 * As the fixed bottom sheet the sidebar folds away while nothing is
 * selected (it only says "select something") and unfolds on a selection. */
const collapsed = ref(false)

watch(
  sel,
  (s) => {
    collapsed.value = s === null
  },
  { immediate: true },
)

/* ---- panel actions ---- */

async function patchPanelSafe(data: Partial<Panel>): Promise<void> {
  const p = panelSel.value
  if (!p) return
  try {
    await dash.patchPanel(p.id, data)
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

function onNameEnter(e: KeyboardEvent): void {
  // Route through blur so a single handler applies the rename.
  const el = e.target as HTMLInputElement
  el.blur()
}

async function onNameBlur(e: FocusEvent): Promise<void> {
  const p = panelSel.value
  if (!p) return
  const name = (e.target as HTMLInputElement).value.trim()
  if (!name || name === p.name) return
  await patchPanelSafe({ name })
}

async function onEnabledChange(e: Event): Promise<void> {
  await patchPanelSafe({ is_enabled: (e.target as HTMLInputElement).checked })
}

async function onPanelBoxField(field: 'x' | 'y' | 'w' | 'h', e: Event): Promise<void> {
  const p = panelSel.value
  if (!p) return
  const raw = Number((e.target as HTMLInputElement).value)
  if (!Number.isFinite(raw)) return
  const box: Box = { ...dash.boxOf(p) }
  box[field] = Math.round(raw)
  try {
    await dash.commitPanelLayout(p.id, box)
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

async function onBringToFront(): Promise<void> {
  const p = panelSel.value
  if (!p) return
  try {
    await dash.bringToFront(p.id)
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

function onEditGraph(): void {
  const p = panelSel.value
  if (!p) return
  dash.requestEditGraph(p.id)
}

async function onDeletePanel(): Promise<void> {
  const p = panelSel.value
  if (!p) return
  if (!confirm('Delete this panel?')) return
  try {
    await dash.deletePanel(p.id)
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

/* ---- widget actions ---- */

async function patchWidgetData(patchData: Record<string, any>): Promise<void> {
  const s = sel.value
  const n = widgetSel.value
  if (!s || s.kind !== 'widget' || !n) return
  try {
    await dash.setWidgetData(s.panelId, s.nodeId, patchData)
    // Keep the local node in sync so the form reflects the persisted values.
    Object.assign(n.data, patchData)
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

function onWidgetLabel(e: Event): void {
  const n = widgetSel.value
  if (!n) return
  const v = (e.target as HTMLInputElement).value
  if (v !== (n.data.label ?? '')) void patchWidgetData({ label: v })
}

function onIntInputField(field: 'min' | 'max', e: Event): void {
  const n = widgetSel.value
  if (!n) return
  const raw = Number((e.target as HTMLInputElement).value)
  if (!Number.isFinite(raw)) return
  if (raw !== n.data[field]) void patchWidgetData({ [field]: raw })
}

function onButtonColor(e: Event): void {
  void patchWidgetData({ color: (e.target as HTMLSelectElement).value })
}

function onButtonCustomColor(e: Event): void {
  void patchWidgetData({ custom_color: (e.target as HTMLInputElement).value })
}

function onDecimals(e: Event): void {
  const n = widgetSel.value
  if (!n) return
  let v = Math.round(Number((e.target as HTMLInputElement).value))
  if (!Number.isFinite(v)) return
  v = Math.min(4, Math.max(0, v))
  if (v !== n.data.decimals) void patchWidgetData({ decimals: v })
}

function onUnit(e: Event): void {
  const n = widgetSel.value
  if (!n) return
  const v = (e.target as HTMLInputElement).value
  if (v !== (n.data.unit ?? '')) void patchWidgetData({ unit: v })
}

function onChartField(field: 'device' | 'key' | 'window_minutes', e: Event): void {
  const n = widgetSel.value
  if (!n) return
  if (field === 'window_minutes') {
    const raw = Math.round(Number((e.target as HTMLInputElement).value))
    if (!Number.isFinite(raw)) return
    if (raw !== n.data.window_minutes) void patchWidgetData({ window_minutes: raw })
    return
  }
  const v = (e.target as HTMLInputElement).value
  if (v !== (n.data[field] ?? '')) void patchWidgetData({ [field]: v })
}

async function applyWidgetLayout(next: WidgetLayout): Promise<void> {
  const s = sel.value
  if (!s || s.kind !== 'widget') return
  try {
    await dash.setWidgetLayout(s.panelId, s.nodeId, next)
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

function onWidgetLayoutField(field: 'x' | 'y' | 'w' | 'h', e: Event): void {
  const lay = widgetLayout.value
  if (!lay) return
  const raw = Number((e.target as HTMLInputElement).value)
  if (!Number.isFinite(raw)) return
  const next: WidgetLayout = { ...lay }
  next[field] = Math.round(raw)
  widgetLayout.value = next
  void applyWidgetLayout(next)
}

function setWidgetRotation(rot: Rotation): void {
  const lay = widgetLayout.value
  if (!lay) return
  const next: WidgetLayout = { ...lay, rot }
  widgetLayout.value = next
  void applyWidgetLayout(next)
}
</script>

<style scoped>
.props-sidebar {
  width: 300px;
  flex-shrink: 0;
  background: rgba(255, 255, 255, 0.05);
  border-radius: 12px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-y: auto;
  /* Fixed while editing: stays visible instead of scrolling away. */
  position: sticky;
  top: 8px;
  max-height: calc(100vh - 160px);
}

/* Narrow screens only: the collapse toggle of the fixed bottom sheet. */
.props-toggle { display: none; }

@media (max-width: 768px) {
  /* Fixed bottom sheet: the canvas keeps the full width above it. */
  .props-sidebar {
    position: fixed;
    top: auto; /* resets the sticky offset above */
    left: 10px;
    right: 10px;
    bottom: 10px;
    width: auto;
    max-height: 45vh;
    z-index: 50;
    background: #1e1e1e;
    box-shadow: 0 -8px 24px rgba(0, 0, 0, 0.45);
  }
  .props-toggle {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-shrink: 0;
    padding: 8px 10px;
    border: none;
    border-radius: 6px;
    background: transparent;
    color: #ccc;
    font: inherit;
    font-size: 0.85rem;
    text-transform: uppercase;
    letter-spacing: 1px;
    cursor: pointer;
  }
  .props-toggle-chevron {
    color: #00ff88;
    transition: transform 0.2s;
  }
  .props-toggle-chevron.collapsed {
    transform: rotate(180deg);
  }
  .props-sidebar.collapsed > :not(.props-toggle) {
    display: none;
  }
}

.props-title {
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #aaa;
}

.props-empty {
  color: #666;
  font-style: italic;
  font-size: 0.85rem;
}

.type-badge {
  align-self: flex-start;
  padding: 2px 8px;
  border-radius: 6px;
  background: rgba(0, 255, 136, 0.12);
  border: 1px solid rgba(0, 255, 136, 0.35);
  color: #00ff88;
  font-size: 0.72rem;
  font-family: monospace;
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
.field input[type='color'] {
  padding: 2px;
  height: 30px;
}

.check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 0.85rem;
  color: #ccc;
  cursor: pointer;
}

.grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.rot-row {
  display: flex;
  gap: 6px;
}
.rot-btn {
  flex: 1;
  padding: 5px 0;
}
.rot-btn.active {
  background: rgba(0, 255, 136, 0.15);
  border: 1px solid rgba(0, 255, 136, 0.4);
  color: #00ff88;
}

.btn-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 4px;
}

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
.btn-danger {
  background: transparent;
  color: #ff4444;
  border: 1px solid rgba(255, 68, 68, 0.4);
}
.btn-danger:hover {
  background: rgba(255, 68, 68, 0.1);
}
</style>