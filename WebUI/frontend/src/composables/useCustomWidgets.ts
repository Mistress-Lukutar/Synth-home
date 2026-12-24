import { reactive, readonly } from 'vue'
import * as api from '../api'

/* Custom widget runtime.
 *
 * A custom widget package ships a manifest (widget.json) plus a design module
 * (widget.js). The design module is a plain ES module loaded at runtime via
 * dynamic import(); it cannot resolve a bare 'vue' specifier, so main.ts
 * exposes the Vue runtime helpers on globalThis (see widgetSdk). Design
 * modules default-export a component options object; `template` strings are
 * compiled by the full Vue build aliased in vite.config.ts.
 *
 * This composable is the single store for installed widgets: it fetches the
 * list, imports each design module once (re-importing when the package mtime
 * changes) and exposes component + manifest so PanelCard can render
 * `<component :is>` for a graph node of type `custom.<id>`. */

export interface WidgetManifest {
  id: string
  name: string
  version: string
  author: string
  description: string
  entry: string
  entry_mtime: number
  node_type: string
  node_label: string
  node_description: string
  default_size: { w: number; h: number }
  inputs: { name: string; label: string; type: string }[]
  outputs: { name: string; label: string; type: string }[]
  params: Record<string, any>[]
}

interface CustomWidgetState {
  /** node_type -> manifest */
  manifests: Record<string, WidgetManifest>
  /** node_type -> imported component (undefined while loading / on error) */
  components: Record<string, any>
  /** node_type -> error message when a design module failed to import */
  errors: Record<string, string>
  loaded: boolean
}

const state = reactive<CustomWidgetState>({
  manifests: {},
  components: {},
  errors: {},
  loaded: false,
})

/** node_type -> entry mtime of the currently imported module (re-import hook). */
const loadedMtimes = new Map<string, number>()
/** In-flight import promises keyed by node_type (shared across renders). */
const importing = new Map<string, Promise<void>>()

async function importDesign(widget: WidgetManifest): Promise<void> {
  const url = api.customWidgetModuleUrl(widget)
  try {
    const mod = await import(/* @vite-ignore */ url)
    state.components[widget.node_type] = mod.default || mod
    delete state.errors[widget.node_type]
    loadedMtimes.set(widget.node_type, widget.entry_mtime)
  } catch (e: any) {
    state.components[widget.node_type] = undefined
    state.errors[widget.node_type] = e?.message || String(e)
    loadedMtimes.delete(widget.node_type)
    console.error('Custom widget import failed:', widget.node_type, e)
  }
}

function ensureImported(widget: WidgetManifest): void {
  if (importing.has(widget.node_type)) return
  // Skip when the exact module version is already loaded; a changed mtime
  // (re-imported package) forces a fresh import without a page reload.
  if (loadedMtimes.get(widget.node_type) === widget.entry_mtime && !state.errors[widget.node_type]) {
    return
  }
  importing.set(
    widget.node_type,
    importDesign(widget).finally(() => importing.delete(widget.node_type)),
  )
}

/** Load (or reload) the widget catalogue and import every design module. */
async function loadWidgets(): Promise<void> {
  try {
    const list = await api.listCustomWidgets()
    const manifests: Record<string, WidgetManifest> = {}
    for (const w of list) manifests[w.node_type] = w
    state.manifests = manifests
    state.loaded = true
    // Drop components of uninstalled widgets so stale nodes stop rendering.
    for (const nodeType of Object.keys(state.components)) {
      if (!manifests[nodeType]) {
        delete state.components[nodeType]
        delete state.errors[nodeType]
        loadedMtimes.delete(nodeType)
      }
    }
    for (const w of list) ensureImported(w)
  } catch (e: any) {
    console.error('Failed to load custom widgets:', e)
  }
}

export function useCustomWidgets() {
  return {
    state: readonly(state) as Readonly<CustomWidgetState>,
    loadWidgets,
    getManifest: (nodeType: string): WidgetManifest | undefined => state.manifests[nodeType],
    getComponent: (nodeType: string): any => state.components[nodeType],
    getError: (nodeType: string): string | undefined => state.errors[nodeType],
    isCustom: (nodeType: string): boolean => nodeType.startsWith('custom.'),
  }
}