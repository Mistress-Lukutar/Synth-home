<template>
  <div class="dashboard-page">
    <!-- Toolbar -->
    <div class="toolbar">
      <h2 class="panel-title">Dashboard</h2>
      <div class="toolbar-actions">
        <!-- Adding panels is an edit-mode action: the button (and its modal)
             is hidden in view mode. -->
        <button
          v-if="dash.state.editMode"
          class="btn btn-secondary btn-small"
          @click="showAddModal = true"
        >
          + Add Panel
        </button>
        <button
          class="btn btn-small edit-toggle"
          :class="{ active: dash.state.editMode }"
          @click="dash.toggleEditMode()"
        >
          {{ dash.state.editMode ? 'View' : 'Edit' }}
        </button>
      </div>
    </div>
    <div v-if="dash.state.editMode" class="edit-hint">
      <span class="hint-wide">Drag panels to move · corner/edge handles to resize · drag background to pan · wheel to zoom · click a widget to edit its properties</span>
      <span class="hint-narrow">Drag to move · handles to resize · drag the background to pan · tap a widget for its properties</span>
    </div>

    <!-- Canvas + properties sidebar (fixed while editing so selecting never
         reflows or covers the scene) -->
    <div class="dash-body">
      <div class="canvas-wrap">
        <DashboardCanvas />
      </div>
      <PropertiesSidebar v-if="dash.state.editMode" />
    </div>

    <!-- Node graph editor modal -->
    <NodeEditor
      v-if="editingPanel"
      :panel-id="editingPanel.id"
      :panel-name="editingPanel.name"
      @close="dash.requestEditGraph(null)"
      @saved="onGraphSaved"
    />

    <!-- Add-panel modal (edit mode only) -->
    <PanelCreateModal
      v-if="showAddModal"
      @close="showAddModal = false"
      @add="onAddPanel"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useHubStore } from '../composables/useHubStore'
import { useDashboard } from '../composables/useDashboard'
import DashboardCanvas from './DashboardCanvas.vue'
import PropertiesSidebar from './dashboard/PropertiesSidebar.vue'
import PanelCreateModal from './dashboard/PanelCreateModal.vue'
import type { PanelCreatePayload } from '../composables/useDashboard'
import NodeEditor from './NodeEditor.vue'

const store = useHubStore()
const dash = useDashboard()
const showAddModal = ref(false)

/** Panel whose graph editor is open; undefined closes the modal. */
const editingPanel = computed(() => {
  const id = dash.state.editingPanelId
  if (id === null) return undefined
  return store.state.panels.find((p) => p.id === id)
})

async function onAddPanel(payload: PanelCreatePayload): Promise<void> {
  try {
    await dash.createPanel(payload.name, payload.panelType, payload.box, payload.deviceIeee)
    showAddModal.value = false
  } catch {
    // Backend request failures are visible in the application log panel.
  }
}

async function onGraphSaved(): Promise<void> {
  dash.requestEditGraph(null)
  dash.bumpGraphTick()
  await store.loadPanels()
}
</script>

<style scoped>
.dashboard-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.toolbar-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}

.panel-title {
  font-size: 1rem;
  color: #aaa;
  text-transform: uppercase;
  letter-spacing: 1px;
  flex-shrink: 0;
}

.edit-hint {
  font-size: 0.75rem;
  color: #888;
  font-style: italic;
}
.hint-narrow { display: none; }

.dash-body {
  display: flex;
  gap: 12px;
  align-items: stretch;
}
.canvas-wrap {
  flex: 1;
  min-width: 0;
}

@media (max-width: 768px) {
  /* The properties sidebar leaves the flow as a fixed bottom sheet. */
  .dash-body { flex-direction: column; }
  .hint-wide { display: none; }
  .hint-narrow { display: inline; }
  /* Keep the bottom of the scene reachable above the open sheet. */
  .dash-body:has(.props-sidebar:not(.collapsed)) { padding-bottom: 46vh; }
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

.edit-toggle.active {
  background: rgba(0, 255, 136, 0.15);
  color: #00ff88;
  border: 1px solid rgba(0, 255, 136, 0.4);
}
</style>