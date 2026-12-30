# AGENTS.md - ZigbeeHUB

## Project Structure

The repository contains only the WebUI (FastAPI + Vue 3). The Zigbee side is
Zigbee2MQTT running on a Raspberry Pi, talking to an ESP32-C6 coordinator
over the ZBOSS NCP serial protocol — the coordinator firmware comes from
[tostmann/esp-coordinator](https://github.com/tostmann/esp-coordinator) and
is NOT built from this repo.

```
ZigbeeHUB/
├── .agents/                # Temporary scripts and WIP files (not tracked)
├── AGENTS.md               # This file
├── deploy/                 # Raspberry auto-deploy scripts (zh-deploy.sh)
└── WebUI/                  # FastAPI web application (Python)
    ├── app/                # Backend (routers, services, models)
    ├── frontend/           # Vue 3 SPA
    ├── alembic/            # DB migrations
    └── tests/              # pytest suite
```

## Zigbee Stack (Raspberry Pi)

- **Coordinator:** ESP32-C6 running esp-coordinator (ZBOSS NCP firmware,
  flashed as a single factory image at offset `0x0`).
- **Broker:** Mosquitto (`127.0.0.1:1883`, anonymous, systemd `mosquitto`).
- **Zigbee2MQTT:** code in `~/zigbee2mqtt` (git clone + pnpm build), systemd
  service `zigbee2mqtt.service`, `serial.adapter: zboss`, port `/dev/ttyACM0`.
  **Config and data live in `~/.z2m/`** (`cli.js` sets `ZIGBEE2MQTT_DATA`),
  NOT in the repo's `data/` directory. The Z2M frontend runs on port 8080;
  the WebUI listens on 8012 (`.env`), so they coexist.
  `availability.enabled: true` is set — the availability extension pings
  stale devices and publishes `<name>/availability` (`{"state": online|offline}`),
  which the WebUI maps to liveness. The coordinator itself appears in
  `bridge/devices` as `type: Coordinator` and is filtered out of the WebUI
  device list (it is not a removable device).
- **WebUI transport:** `WebUI/app/services/z2m_client.py` (aiomqtt) —
  subscribes to `zigbee2mqtt/#` and re-emits the legacy event vocabulary
  (`device_list`, `state_change`, `ping_result`, `device_joined/left`) that
  the rest of the app consumes. Broker URL: `Z2M_MQTT_SERVER` setting
  (default `mqtt://127.0.0.1:1883`).

### Coordinator firmware updates

Firmware is no longer part of the repo. To update: download the esp32c6
factory image from a tostmann/esp-coordinator release, verify the sha256,
then flash from the Pi:

```bash
~/.local/share/zh/esptool-venv/bin/esptool --chip esp32c6 -p /dev/ttyACM0 \
    write_flash 0x0 esp-coordinator-esp32c6-<ver>-factory.bin
```

Stop `zigbeehub-webui.service` during the write (it owns the serial port) and
restart afterwards; Z2M reconnects to the NCP on its own.

## Naming Conventions

### WebUI backend
- Use snake_case for files and functions
- Use UPPER_CASE for macros and constants
- Hub-facing modules: `z2m_` (transport), `hub_` (business logic)

## Git Workflow

1. **Main branch**: `main` - stable releases only
2. **Develop branch**: `develop` - integration branch
3. **Feature branches**: `feature/{name}` - new features

## Deployment (Raspberry Pi)

Deployment targets `lukutar@lukutar.local` (repo mirror at `~/Synth-home`,
services `zigbeehub-webui.service`, `zigbee2mqtt.service`, `mosquitto.service`,
ESP32-C6 controller on `/dev/ttyACM0`).

- **Auto-deploy:** `zigbeehub-deploy.timer` runs `~/bin/zh-deploy.sh`
  every minute. The script self-updates from `deploy/` in the repo, pulls
  `origin/master`, and then:
  - `WebUI/pyproject.toml` changed → reinstall the venv package;
  - `WebUI/alembic/` changed → run DB migrations;
  - `WebUI/frontend/` changed → rebuild the frontend bundle;
  - finally restart the WebUI service.
  There is no firmware flashing step anymore — the coordinator firmware is
  managed outside the repo (see above).
- **Ops commands** (run on the Pi):
  - `~/bin/zh-deploy.sh --force [sha]` — re-run the whole pipeline (retry
    after an error) or move the mirror to an explicit commit (rollback) and
    redeploy; refuses to reset a dirty mirror;
  - `sudo -n systemctl restart zigbeehub-webui.service` — force UI restart;
  - `journalctl -u zigbeehub-webui.service -u zigbee2mqtt.service -u zigbeehub-deploy.service -n 50`
    — inspect deploy/Z2M logs;
  - Z2M config: `~/.z2m/configuration.yaml` (set by `cli.js` via
    `ZIGBEE2MQTT_DATA`; the repo-adjacent `zigbee2mqtt/data/` is NOT read),
    then `sudo systemctl restart zigbee2mqtt`.
- **sudoers:** `lukutar` has NOPASSWD rights for
  `/bin/systemctl {stop,start,restart} zigbeehub-webui.service`
  (`/etc/sudoers.d/`).

## Xiaomi Private Cluster (0xFCC0) — handled by Zigbee2MQTT

The Aqara H2 plug (WP-P01D) pushes telemetry over the Lumi private cluster
0xFCC0. Zigbee2MQTT decodes it natively for this model: state keys arrive as
`power` (W), `voltage` (V), `current` (A), `energy` (kWh),
`device_temperature` (°C), `power_outage_count`. `z2m_client` converts them
into the WebUI state keys (`power_w`, `voltage_v`, `current_ma`,
`energy_kwh`/`energy_wh`, `temperature_c`, `power_outages`) and emits them
as ordinary `state_change` events — no firmware decoding, no polling
fallback. Z2M pushes state on change; the WebUI only samples it.

Known Z2M quirks for this hardware:
- **Ghost EP2** (Z2M issue #33578): endpoint 2 mirrors genOnOff and can
  overwrite the real state. The device card offers the On/Off toggle on EP1
  only for devices that also expose an Analog Input EP (cluster 12); plain
  lamps keep per-EP toggles.
- **WS-EUK01 configure**: Z2M writes to 0xFCC0 can fail while the battery
  device sleeps (harmless; Z2M retries on its own).

## Zigbee Groups

Groups let one command control several devices (groupcast). Membership is
mirrored into Zigbee2MQTT, which addresses groups by name.

- **Storage / API:** `groups` + `group_members` tables (migration
  `b7f0c31a9d42`), `app/services/group_manager.py` CRUD with best-effort
  membership sync (per-ieee failures reported in the `sync` field of the
  response). Router `/api/groups` (GET/POST/PATCH/DELETE). UI: Groups panel
  in the Devices tab.
- **Z2M sync contract:** `bridge/request/group/add` creates the group
  (`friendly_name` + numeric `id` = the DB group address) and
  `bridge/request/group/options` (`{"id": name, "options": {"members": [...]}}`)
  replaces the member list; removal via `bridge/request/group/remove`
  (`{"id": name}`). Z2M 2.14 rejects the old single-request shape.
- **Groupcast:** publishes to `zigbee2mqtt/<group_name>/set` — one frame,
  members do not answer (fire-and-forget, no pending tracking).
- **Graph:** `group_picker` node (category `group`, green `device`-typed port
  carrying `{"group": <id>}`) feeds the set nodes; `device_set_*` executors
  groupcast when the target is a group, unicast otherwise. Read/telemetry
  nodes stay device-only.

## Network Commands and API Keys

Local-network automation over HTTP, driven by graph triggers.

- **Node `network_request`** (category `network`): input `trigger`; config
  `command` (curl-like text) + `timeout_s` (default 10). Outputs:
  `response` (body text, truncated at 64 Ki chars), `ok` (bool — HTTP 2xx),
  `status_code` (int, 0 when the request never completed) and `done`
  (trigger — fires on every run, success or failure, so panel widgets can
  refresh after a request). Failures are reported through `ok`/`response`,
  they never raise, so automations can branch on them.
- **Node `network_wol`** (category `network`): input `trigger`; config
  `mac` (any common MAC notation) + `port` (default 9). Sends a UDP WoL
  magic packet to `255.255.255.255`; outputs `ok`/`response`.
- **Node `bool_to_text`** (category `primitive`): bool input → `text` output
  via the `true_text`/`false_text` config fields — used to feed status
  widgets (e.g. Online/Offline) from a request's `ok`.
- **Engine note:** the BFS caches trigger-node outputs in the data cache,
  so a data input resolved from an already-executed trigger node reuses the
  fresh value instead of re-running the node (no doubled side effects).
- **Command syntax:** parsed in-process with `shlex` — no shell is involved.
  Optional leading `curl`; supported flags: `-X/--request`, `-H/--header`,
  `-d/--data` (+`--data-raw`/`--data-binary`, multiple values joined with
  `&`), `-L/--location`, `-m/--max-time`, `-u/--user`, `-k/--insecure`;
  `-s/-S` are ignored; any other flag is a command error. The command's
  `-m` overrides `timeout_s`.
- **API keys:** Settings → **API → API Keys**. Stored in the `api_keys`
  table (migration `c41e8a7f52d9`), values **Fernet-encrypted at rest**;
  the encryption key lives in `secret.key` (generated on first use, mode
  0600, gitignored, path via `SECRET_KEY_FILE` setting). Commands reference
  keys as `${NAME}` placeholders (names must match
  `[A-Za-z_][A-Za-z0-9_]*`); substitution happens at execution time from
  the in-memory cache (`app/services/api_key_store.py`, warmed at startup,
  kept in sync by CRUD). The REST API (`/api/api_keys`) is write-only for
  values — listings never include a secret. Logs record the command
  template, never the resolved values.
- **Dependencies:** `httpx` (requests) and `cryptography` (Fernet) are
  runtime deps; the deploy script reinstalls the venv when `pyproject.toml`
  changes.

## Telemetry Panels, Charts and Triggers

Device telemetry (Lumi private cluster 0xFCC0 via Z2M plus standard metering
clusters) is exposed to the automation/panel system as ordinary state keys:
`power_w`, `energy_kwh`/`energy_wh`, `voltage_v`, `current_ma`,
`temperature_c`, `power_outages`, plus `on`/`level`/color keys.

- **History:** trigger-driven capture only — the `telemetry_record` node
  samples whitelisted keys from the hub device cache into an in-memory ring
  buffer (`app/services/telemetry_history.py`) when a trigger fires, and
  broadcasts `telemetry_recorded` over SSE. `DeviceStateManager` no longer
  records anything by itself.
  `GET /api/devices/{ieee}/history?key=<key>&window_s=<s>` returns
  `[[epoch_s, value], ...]` newest-first for charts.
- **Nodes:** `read_device_state` (cached state key -> float value),
  `telemetry_record` (capture a configured device+key into history on
  trigger), `trigger_interval` (APScheduler job emitting a trigger every
  `interval_s` seconds), `panel_float_output` (label/unit/decimals),
  `panel_chart` (device + key + window; pure frontend widget that loads the
  history API on mount and refreshes on `telemetry_recorded` events).
- **Node log verbosity:** trigger nodes expose a `log_level` select field
  (`info` / `warning`, default `warning`). `GraphExecutor` sets a contextvar
  for the duration of a graph run and `log_stream.NodeLogLevelFilter` (on the
  root handlers, so both stdout/journal and the WebUI stream) drops records
  below it; APScheduler job-wrapper lines are resolved through the node-id map
  kept by `PanelTriggerService`. Raise a node to `info` to get its per-tick
  logs back.
- **Example wiring** (consumption panel): `trigger_device_event`
  (state_change, device filter) -> `read_device_state` (key=power_w) ->
  `panel_float_output`; thresholds via `math_compare` -> `flow_if` ->
  `device_set_on_off`. Chart capture: `trigger_interval` (e.g. 60 s) ->
  `telemetry_record` (device + key); a `panel_chart` widget on the same
  panel shows the series. Without a wired trigger nothing is recorded and
  the chart stays empty.
- Values arrive via Z2M pushes (mains devices report on change; battery
  devices report on change/action). The legacy ZCL polling loop is gone —
  raw attribute reads do not exist in Zigbee2MQTT; `read_attr*` endpoints
  answer from the cache. `telemetry_record` reads the cache, so a tick with
  no cached value records nothing (no fake points, no extra Zigbee traffic).

## WebUI Shell and Dashboard Canvas

The frontend is a Vue 3 SPA with hash-routed tabs: `#/dashboard` (default),
`#/devices`, `#/settings` (connection panel, network, hub info, event log and
password change). The dashboard is a free-form canvas: panels are absolutely
positioned blocks on a 10 px grid; `composables/useDashboard.ts` is the single
store for the grid model, selection, edit mode and layout persistence. Panel
boxes persist to `Panel.layout`; widget boxes plus quarter-turn rotation
persist to the graph node `data.layout`. The Edit/View toggle switches
between interacting with panels and moving/resizing them; in edit mode a
properties sidebar edits the selected panel or widget.

Panels come in two `Panel.panel_type` flavours (migrations `e5f2a9c47b13`,
`b8d4e2f19a67`): `graph` (default) renders the node-graph widgets, `devices`
renders one `DeviceCard` (the device named by `Panel.device_ieee`) inside the
panel box (scrollable, frozen in edit/disabled modes, single column in
compact view). Adding panels and renaming them are edit-mode-only actions:
the toolbar's `+ Add Panel` button (hidden in view mode) opens
`dashboard/PanelCreateModal.vue` — type, name and geometry fields with a
scaled grid preview, seeded from `useDashboard.freeSlot()`; for devices the
name field is replaced by a device picker and the panel name becomes the
device name. Renaming lives in the properties sidebar, which hides graph
editing for devices panels.

View mode adapts to narrow viewports without touching the stored layouts.
At or below 768 px (the app-wide mobile breakpoint, `COMPACT_MAX_WIDTH_PX`
in `useDashboard.ts`) the canvas becomes one full-width column: panels stack
in reading order and `PanelCard` re-flows its widgets (`flow` prop, row
inference in `components/dashboard/flow.ts`) — authored rows wrap, widgets
keep their size, rotation is ignored. Wider viewports keep the scene at 1:1
and scroll sideways when it overflows. Edit mode always shows the authored
canvas; on narrow screens the properties sidebar becomes a fixed,
collapsible bottom sheet and the canvas gets `touch-action: none` so drags
are not taken over by page scrolling.

## Custom Widgets

User-defined dashboard widgets that are also graph nodes. A widget package is a
directory under `WebUI/custom_widgets/<id>/` (gitignored — runtime data, not
repo content) holding two files:

- **`widget.json`** — the manifest, the single source of truth that binds the
  design to the graph node. Validated by `app/models/widget_schemas.py`
  (`WidgetManifest`). Top-level: `format` (`"zigbeehub.widget"`),
  `format_version` (`1`), `id` (`^[a-z][a-z0-9_]{0,31}$`, must equal the
  directory name), `name`, `version` (`X.Y.Z`), `author`, `description`,
  `entry` (relative `*.js`/`*.mjs`). The `node` block describes the graph
  node: `inputs` (data ports, graph → widget), `outputs` (**must all be
  `type: "trigger"`** — these are the widget's buttons), `params` (reuse
  `NodeConfigField`, rendered as inline config fields on the graph canvas),
  `default_size` (`{w, h}` in grid units), optional `label` / `description` /
  `type` override.
- **`widget.js`** — the design module: a plain ES module loaded at runtime via
  dynamic `import()`. It cannot resolve a bare `vue` specifier, so `main.ts`
  exposes the Vue runtime on `globalThis.__zigbeehubWidgetSdk`. The module
  default-exports a component options object; a `template` string is compiled
  by the full Vue build (aliased in `vite.config.ts`). Props from `PanelCard`:
  `values` (input values keyed by port name), `config` (manifest param
  defaults merged with inline node edits), `panelId`, `nodeId`, `enabled`
  (`panel.is_enabled` — self-running widgets must freeze their timers while
  `false`, e.g. segment_clock); it emits `button(port)`.

**Wiring.** The backend auto-prepends a reserved `trigger` flow input to every
custom node. On a flow trigger the generic `CustomWidgetExecutor`
(`app/services/node_executors/custom_widget.py`) publishes the resolved input
values to panel output state `_out_<node_id>` (broadcast over SSE
`panel_output`, same path as standard output widgets). A button press arrives
as `POST /api/panels/{id}/input` with `{"button": "<port>"}`; the executor
validates the port against the manifest's trigger outputs and emits it so
downstream nodes run (mirrors `panel_button_input`).

**Registry sync.** `sync_custom_widgets()` mirrors installed packages into
`NodeRegistry` (category `custom`, type `custom.<id>`) and `NODE_EXECUTORS` at
startup and after every import/delete. Uninstalled packages drop their node
type and executor; nodes still referencing them render a "not installed"
fallback.

**Storage / API.** `app/services/custom_widget_store.py` (`CustomWidgetStore`)
scans, validates, installs from zip (zip-slip, symlink, suffix and size
guarded) and uninstalls. `app/routers/custom_widgets.py` exposes
`GET /api/custom_widgets` (list), `POST /api/custom_widgets/import` (multipart
zip), `DELETE /api/custom_widgets/{id}`, and
`GET /api/custom_widgets/{id}/files/{path}` (serves design modules/assets;
auth accepts `?token=` because dynamic `import()` cannot set headers).
Imports/deletes broadcast SSE `custom_widgets_changed`; the frontend
(`composables/useCustomWidgets.ts`) reloads the catalogue and re-imports
changed modules (mtime cache-bust). The Settings page imports/removes packages.

## WebUI State Management

The WebUI uses a single authority for persisted device state.

- **Source of truth:** `Device.state` in the database.
- **Only valid writers:** `DeviceStateManager` (`app/services/device_state_manager.py`) updates `Device.state`.
- **Transport contract (Zigbee2MQTT over MQTT):**
  - `state_change` events — synthesized by `z2m_client` from Z2M state topics
    as pseudo-ZCL changes (cluster/attribute/endpoint/value, units converted
    to wire format) — carry actual values and are the only events that update
    `Device.state`.
  - Zigbee2MQTT has no per-command acks; `*_ack`/`command_status` events are
    legacy and no longer emitted. Commands resolve when the MQTT publish
    succeeds (`delivered`); the real value lands later via `state_change`.
  - Liveness: the Z2M availability extension pings devices itself and
    publishes `<name>/availability`; `z2m_client` maps it to `ping_result`
    events. `state_change` also marks a device online. Timeouts never mark
    offline.
- **Command lifecycle:** `HubService.send_command` registers each command in
  `DeviceStateManager`. Unresolved entries are reaped after a TTL (see
  `DeviceStateManager.sweep_expired`).
- **Automation:** graph node executors send commands through `HubService` and
  read state from the in-memory cache (`HubService.get_cached_devices()`).
  They never write to the database directly.
- **Frontend:** the UI reflects pending commands via `pendingCommands`, but
  it only mutates `device.state` on `state_change` events. The legacy ZCL
  attribute polling (`pollDevices`/readAttrBatch) was removed — Z2M pushes
  state on change.

## Important Notes

- All documentation and code in **English**
- **Temporary scripts and WIP files go to `.agents/` only - not tracked in git**
- Datasheets are confidential - do not commit without checking licenses
- Manufacturing files are generated outputs - use releases for distribution
- The old serial firmware (`firmware/`) was removed from the repo; its history
  stays in git. The coordinator runs esp-coordinator instead (see above).