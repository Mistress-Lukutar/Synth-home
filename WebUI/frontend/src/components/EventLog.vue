<template>
  <div class="log-panel">
    <div class="log-actions">
      <input
        v-model="filterText"
        type="text"
        class="form-input log-filter"
        placeholder="Filter logs..."
      />
      <button class="btn btn-small btn-secondary" @click="copyFiltered">Copy</button>
      <button class="btn btn-small btn-secondary" @click="clearLogs">Clear</button>
    </div>
    <div class="log-box" ref="logRef">
      <div v-if="filteredRecords.length === 0" class="log-line log-empty">
        {{ store.state.logRecords.length === 0 ? 'Waiting for logs...' : 'No matching log records.' }}
      </div>
      <div v-for="(rec, i) in filteredRecords" :key="i" class="log-line">
        <span class="log-time">[{{ formatTime(rec.ts) }}]</span>
        <span class="log-level" :class="'lvl-' + rec.level.toLowerCase()">{{ rec.level }}</span><span class="log-sep">:</span><span class="log-logger">{{ rec.logger }}</span><span class="log-sep">: </span><span class="log-msg">{{ rec.msg }}{{ rec.exc ? '\n' + rec.exc : '' }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch, nextTick, computed, onMounted } from 'vue'
import { useHubStore } from '../composables/useHubStore'
import type { LogRecord } from '../api'

const store = useHubStore()
const logRef = ref<HTMLDivElement | null>(null)
const filterText = ref('')

onMounted(() => {
  // Seed from the backend ring buffer; live records arrive via SSE.
  store.loadLogs()
})

function formatTime(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString(undefined, { hour12: false })
}

/* Journal-style line: [time] LEVEL:logger: msg (mirrors journalctl output). */
function lineText(rec: LogRecord) {
  return `[${formatTime(rec.ts)}] ${rec.level}:${rec.logger}: ${rec.msg}${rec.exc ? '\n' + rec.exc : ''}`
}

const filteredRecords = computed(() => {
  const q = filterText.value.trim().toLowerCase()
  if (!q) return store.state.logRecords
  return store.state.logRecords.filter((rec) => lineText(rec).toLowerCase().includes(q))
})

async function copyFiltered() {
  const text = filteredRecords.value.map(lineText).join('\n')
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    // Fallback for non-secure contexts
    const ta = document.createElement('textarea')
    ta.value = text
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
  }
}

function clearLogs() {
  store.clearLogRecords()
}

watch(() => store.state.logRecords.length, async () => {
  await nextTick()
  if (logRef.value) logRef.value.scrollTop = logRef.value.scrollHeight
})
</script>

<style scoped>
.log-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.log-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
/* The parent page's scoped styles do not reach into this component, so the
 * settings look (inputs/buttons) is repeated here. */
.log-filter {
  width: 240px;
  max-width: 100%;
  background: rgba(0, 0, 0, 0.3);
  border: 1px solid rgba(255, 255, 255, 0.15);
  border-radius: 6px;
  color: #fff;
  padding: 5px 10px;
  font-size: 0.8rem;
  font-family: inherit;
  outline: none;
  transition: border-color 0.2s;
}
.log-filter:focus { border-color: #00ff88; }
.btn {
  padding: 5px 10px;
  border: none;
  border-radius: 6px;
  cursor: pointer;
  font-size: 11px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.1);
  color: #fff;
  transition: background 0.2s;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}
.btn:hover { background: rgba(255, 255, 255, 0.15); }
.log-box {
  height: 420px;
  max-height: 60vh;
  overflow-y: auto;
  background: rgba(0, 0, 0, 0.3);
  border: 1px solid rgba(255, 255, 255, 0.15);
  border-radius: 6px;
  padding: 8px 10px;
  font-family: 'SF Mono', Monaco, Consolas, monospace;
  font-size: 0.75rem;
  line-height: 1.5;
}
.log-box::-webkit-scrollbar { width: 6px; }
.log-box::-webkit-scrollbar-track { background: rgba(0, 0, 0, 0.1); border-radius: 3px; }
.log-box::-webkit-scrollbar-thumb { background: rgba(255, 255, 255, 0.2); border-radius: 3px; }
.log-line { white-space: pre-wrap; word-break: break-word; color: #ccc; margin-bottom: 2px; }
.log-empty { color: #888; }
.log-time { color: #666; margin-right: 6px; }
.log-level { font-weight: 600; color: #888; }
.lvl-error { color: #ff4444; }
.lvl-warning { color: #ffaa44; }
.lvl-critical { color: #ff4444; }
.log-sep { color: #666; }
.log-logger { color: #7aa2c5; }
.log-msg { color: #ccc; }
</style>