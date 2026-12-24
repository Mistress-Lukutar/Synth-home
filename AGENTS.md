# AGENTS.md - ZigbeeHUB

## Firmware Project Details

The firmware is an **ESP-IDF v6.0.2** project targeting **ESP32-C6**.

### Actual Directory Layout
```
ZigbeeHUB/
├── .agents/                # Temporary scripts and WIP files
├── AGENTS.md               # This file
├── firmware/               # ESP-IDF firmware project
│   ├── CMakeLists.txt          # Project-level CMake
│   ├── sdkconfig               # Project configuration (auto-generated for ESP32-C6)
│   ├── main/                   # Main application component
│   │   ├── CMakeLists.txt
│   │   └── main.c
│   ├── components/             # Custom IDF components
│   └── build/                  # Build artifacts (gitignored)
└── WebUI/                  # FastAPI web application (Python)
```

### Adding a New Component

Create a directory under `firmware/components/` with the following structure:

```
firmware/components/<component_name>/
├── CMakeLists.txt
├── Kconfig                 # (optional) component configuration
├── include/
│   └── <component_name>.h
└── <component_name>.c
```

**`CMakeLists.txt` template:**
```cmake
idf_component_register(
    SRCS "<component_name>.c"
    INCLUDE_DIRS "include"
    REQUIRES "esp_event" "nvs_flash"        # public dependencies
    PRIV_REQUIRES "driver"                  # private dependencies
)
```

**Registration in `firmware/main/CMakeLists.txt`:**
Add the component name to `REQUIRES` or `PRIV_REQUIRES`:
```cmake
idf_component_register(
    SRCS main.c
    REQUIRES "my_component"
)
```

### Key ESP-IDF Components Used
- `nvs_flash` — Non-volatile settings storage
- `esp_event` — Inter-component event bus
- `esp_zigbee` / `esp_zboss` — Zigbee stack (to be added)
- `esp_wifi` / `esp_http_server` — Wi-Fi connectivity and REST API (optional)
- `esp_https_ota` — Over-the-air updates

### Build Commands

**The only supported way to build and flash this project on Windows is the
`firmware/build_and_flash.ps1` script** (adapted from the SensorHUB project).
It activates the ESP-IDF environment itself — no manual environment setup is
required or allowed.

> **Rule for AI agents:** if `build_and_flash.ps1` fails, **stop immediately
> and report the failure to the user**. Do NOT look for workarounds: no manual
> `PATH`/`IDF_PATH` setup, no raw `idf.py` invocation with hand-crafted
> environment variables, no alternative toolchains. Show the error output and
> wait for the user's instructions.

Requires **ESP-IDF v6.0.2** installed. The project targets **ESP32-C6**.

### Script paths (auto-configured, overridable via parameters)

| Parameter | Default value |
|-----------|---------------|
| `-IdfPath` | `C:\esp\v6.0.2\esp-idf` |
| `-IdfToolsPath` | `C:\Espressif` |
| `-PythonEnvPath` | `C:\Espressif\tools\python\v6.0.2\venv` |
| `-Port` | `COM3` (USB Serial JTAG) |

### Usage

```powershell
# Build only
.\build_and_flash.ps1 -BuildOnly

# Clean build
.\build_and_flash.ps1 -BuildOnly -Clean

# Build and flash to COM3 (default port)
.\build_and_flash.ps1

# Build, flash, and open the serial monitor
.\build_and_flash.ps1 -Monitor
```

> **Note:** The preferred way is to run the script from a native PowerShell
> prompt as shown above. It can also be invoked from Git Bash / MSYS2 / MinGW
> or from agent shells via `powershell.exe`:
> ```bash
> powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\_Source\ZigbeeHUB\firmware\build_and_flash.ps1" -BuildOnly
> ```
> The script automatically strips the `MSYSTEM` environment variable from its
> process environment so ESP-IDF can activate.

> **Note:** every successful build also publishes `firmware/dist/`
> (bootloader, partition table, app binary plus `manifest.json` with the git
> commit and sha256 of each file). The manifest binds the artifacts to the
> commit that was HEAD when the build ran, so commit firmware sources first,
> rebuild, then commit `firmware/dist/` as its own commit: the raspberry
> auto-deploy flashes from these artifacts and skips (as stale) any commit
> whose firmware sources are not covered by the manifest (see
> "Deployment (Raspberry Pi)" below).

### Linux / macOS (reference only)

The helper script is Windows-only. On other systems use the standard ESP-IDF
flow:

```bash
. $IDF_PATH/export.sh          # activate environment (run first)
idf.py set-target esp32c6      # once per project
idf.py build                   # build
idf.py -p /dev/ttyUSB0 flash   # flash
idf.py monitor                 # serial monitor
idf.py fullclean               # clean build artifacts
```

> **Important:** the target chip is flashed and controlled over the same
> **USB Serial JTAG on COM3** that the WebUI server uses for the JSON protocol.
> Stop the WebUI server before flashing, and restart it afterwards.

## Naming Conventions

### Firmware
- Use snake_case for files and functions
- Use UPPER_CASE for macros and constants
- Main file: `main.c` / `main.cpp`
- Module prefix: `zb_` (zigbee), `hub_`, `com_`

## Git Workflow

1. **Main branch**: `main` - stable releases only
2. **Develop branch**: `develop` - integration branch
3. **Feature branches**: `feature/{name}` - new features

## Deployment (Raspberry Pi)

Deployment always targets the Raspberry Pi at `lukutar@lukutar.local`
(repo mirror at `~/Synth-home`, WebUI service `zigbeehub-webui.service`,
ESP32 controller on `/dev/ttyACM0`). The ESP-IDF toolchain lives on the
Windows dev PC only; the Pi flashes prebuilt artifacts from the repo.

- **Auto-deploy:** `zigbeehub-deploy.timer` runs `~/bin/zh-deploy.sh`
  every minute. The script self-updates itself (and `zh-flash.sh`) from
  `deploy/` in the repo, pulls `origin/master`, and then:
  - `WebUI/pyproject.toml` changed → reinstall the venv package;
  - `WebUI/alembic/` changed → run DB migrations;
  - `WebUI/frontend/` changed → rebuild the frontend bundle;
  - `firmware/` changed → flash the controller via `zh-flash.sh`
    (skipped with a warning when `firmware/dist/manifest.json` does not
    cover the deployed commit);
  - finally restart the WebUI service.
- **Ops commands** (run on the Pi):
  - `~/bin/zh-deploy.sh --force [sha]` — re-run the whole pipeline (retry
    after an error) or move the mirror to an explicit commit (rollback) and
    redeploy; refuses to reset a dirty mirror;
  - `~/bin/zh-flash.sh [sha]` — flash the controller from `firmware/dist/`
    at HEAD or at an explicit commit; stops the WebUI service during the
    write and restarts it afterwards;
  - `sudo -n systemctl restart zigbeehub-webui.service` — force UI restart;
  - `journalctl -u zigbeehub-webui.service -u zigbeehub-deploy.service -n 50`
    — inspect deploy/flash logs.
- **sudoers:** `lukutar` has NOPASSWD rights for
  `/bin/systemctl {stop,start,restart} zigbeehub-webui.service`
  (`/etc/sudoers.d/`); flashing stops the service, so these rules are
  required for the auto-deploy flash path.
- **Manual flash fallback** (if the auto path is broken): build on the PC,
  copy `firmware/dist/*` to the Pi, then
  `sudo systemctl stop zigbeehub-webui.service` +
  `~/.local/share/zh/esptool-venv/bin/esptool --chip esp32c6 -p /dev/ttyACM0
  write_flash --flash-mode dio --flash-size 4MB --flash-freq 80m 0x0
  bootloader.bin 0x8000 partition-table.bin 0x10000 zigbee_hub.bin` +
  `sudo systemctl start zigbeehub-webui.service`. Offsets must match
  `firmware/dist/manifest.json`.

## Xiaomi Private Cluster (0xFCC0)

Xiaomi/Lumi devices push telemetry that standard clusters omit (on the Aqara
H2 plug: voltage, current, device temperature, energy). The firmware decodes
the flat TLV heartbeat (attributes `0xFF01` / `0x00F7`, cluster `0xFCC0`) in
`components/zb_xiaomi` and re-emits it as state changes on cluster `0xFCC0`
with the TLV element id as attribute id; some firmware generations only push
it when bound, so the interview binds the cluster and the WebUI polls
attributes `0x00F7`/`0xFF01` as a fallback.

Decoded state keys (see `DeviceStateManager._apply_attr_to_state`):
`temperature_c` (element 3), `power_outages` (element 5, minus one),
`energy_kwh`/`energy_wh` (element 149), `voltage_v` (element 150, 0.1 V
units), `current_ma` (element 151), `power_w` (element 152). Plain cluster
attributes (0x0200/0x0202/0x0203/0x0206/0x020B/0x0517) pass through as
`0xFCC0` state changes for future mapping. The heartbeat can go silent for
hours; live power then arrives via Electrical Measurement `0x0B04/0x050B`
(AC active power, 0.1 W units), decoded to `power_w` on the reporting
endpoint (some plugs also mirror it on a dedicated Analog Input endpoint).

Endpoint/cluster lists can go stale (truncated by `ZB_MAX_CLUSTERS_PER_EP`
interviews on older firmware); `POST /api/devices/{ieee}/reinterview` drops
the stored list and re-runs the interview.

**Control quirk (Aqara H2 class, verified live):** the EP2 On/Off server is a
ghost mirror — it flips state (and reports) without moving the relay, while
EP1's On/Off tracks and drives the real relay. The device card therefore
offers the On/Off toggle on EP1 only for devices that also expose an Analog
Input EP (cluster 12, the power meter). Plain lamps keep per-EP toggles.

## Zigbee Groups

Groups let one command control several devices (groupcast). Membership is
mirrored into the lamps with ZCL Groups cluster (0x0004) commands.

- **Storage / API:** `groups` + `group_members` tables (migration
  `b7f0c31a9d42`), `app/services/group_manager.py` CRUD with best-effort
  membership sync (Add Group 0x00 / Remove Group 0x04 per changed member,
  per-ieee failures reported in the `sync` field of the response). Router
  `/api/groups` (GET/POST/PATCH/DELETE). UI: Groups panel in the Devices tab.
- **Firmware:** serial commands `on/off/toggle/level/color/color_ct` accept an
  optional `group` field → one frame to the 16-bit group address (APS addr mode
  `ESP_ZB_APS_ADDR_MODE_16_GROUP_ENDP_NOT_PRESENT`, no device lookup, no command
  tracking — members do not answer a groupcast). Raw `zcl_cmd` (ieee, endpoint,
  cluster, cmd_id, payload_hex) drives membership sync; acks only report stack
  acceptance.
- **Graph:** `group_picker` node (category `group`, green `device`-typed port
  carrying `{"group": <id>}`) feeds the set nodes; `device_set_*` executors
  groupcast when the target is a group, unicast otherwise. Read/telemetry nodes
  stay device-only (a groupcast returns no per-device state).

## Telemetry Panels, Charts and Triggers

Device telemetry (see "Xiaomi Private Cluster" above plus metering clusters)
is exposed to the automation/panel system as ordinary state keys:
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
  history API on mount and refreshes on `telemetry_recorded` events — no
  background polling).
- **Example wiring** (consumption panel): `trigger_device_event`
  (state_change, device filter) -> `read_device_state` (key=power_w) ->
  `panel_float_output`; thresholds via `math_compare` -> `flow_if` ->
  `device_set_on_off`. Chart capture: `trigger_interval` (e.g. 60 s) ->
  `telemetry_record` (device + key + endpoint); a `panel_chart` widget on
  the same panel shows the series. Without a wired trigger nothing is
  recorded and the chart stays empty.
- Values reach panels only when reports arrive: mains devices push on
  change; battery devices and unbound Xiaomi clusters may need the WebUI
  polling loop (open dashboard) or a manual `read_attr`. `telemetry_record`
  reads the cache, so a tick with no cached value records nothing (no fake
  points, no extra Zigbee traffic).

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

## Custom Widgets

User-defined dashboard widgets that are also graph nodes. A widget package is a
directory under `WebUI/custom_widgets/<id>/` (gitignored — runtime data, not
repo content) holding two files:

- **`widget.json`** — the manifest, the single source of truth that binds the
  design to the graph node. Validated by `app/models/widget_schemas.py`
  (`WidgetManifest`). Top-level: `format` (`"zigbeehub.widget"`), `format_version`
  (`1`), `id` (`^[a-z][a-z0-9_]{0,31}$`, must equal the directory name), `name`,
  `version` (`X.Y.Z`), `author`, `description`, `entry` (relative `*.js`/`*.mjs`).
  The `node` block describes the graph node: `inputs` (data ports, graph →
  widget), `outputs` (**must all be `type: "trigger"`** — these are the widget's
  buttons), `params` (reuse `NodeConfigField`, rendered as inline config fields on
  the graph canvas), `default_size` (`{w, h}` in grid units), optional `label` /
  `description` / `type` override.
- **`widget.js`** — the design module: a plain ES module loaded at runtime via
  dynamic `import()`. It cannot resolve a bare `vue` specifier, so `main.ts`
  exposes the Vue runtime on `globalThis.__zigbeehubWidgetSdk`. The module
  default-exports a component options object; a `template` string is compiled by
  the full Vue build (aliased in `vite.config.ts`). Props from `PanelCard`:
  `values` (input values keyed by port name), `config` (manifest param defaults
  merged with inline node edits), `panelId`, `nodeId`; it emits `button(port)`.

**Wiring.** The backend auto-prepends a reserved `trigger` flow input to every
custom node. On a flow trigger the generic `CustomWidgetExecutor`
(`app/services/node_executors/custom_widget.py`) publishes the resolved input
values to panel output state `_out_<node_id>` (broadcast over SSE `panel_output`,
same path as standard output widgets). A button press arrives as
`POST /api/panels/{id}/input` with `{"button": "<port>"}`; the executor validates
the port against the manifest's trigger outputs and emits it so downstream nodes
run (mirrors `panel_button_input`).

**Registry sync.** `sync_custom_widgets()` mirrors installed packages into
`NodeRegistry` (category `custom`, type `custom.<id>`) and `NODE_EXECUTORS` at
startup and after every import/delete. Uninstalled packages drop their node type
and executor; nodes still referencing them render a "not installed" fallback.

**Storage / API.** `app/services/custom_widget_store.py` (`CustomWidgetStore`)
scans, validates, installs from zip (zip-slip, symlink, suffix and size guarded)
and uninstalls. `app/routers/custom_widgets.py` exposes `GET /api/custom_widgets`
(list), `POST /api/custom_widgets/import` (multipart zip),
`DELETE /api/custom_widgets/{id}`, and `GET /api/custom_widgets/{id}/files/{path}`
(serves design modules/assets; auth accepts `?token=` because dynamic `import()`
cannot set headers). Imports/deletes broadcast SSE `custom_widgets_changed`; the
frontend (`composables/useCustomWidgets.ts`) reloads the catalogue and re-imports
changed modules (mtime cache-bust). The Settings page imports/removes packages.

## WebUI State Management

The WebUI uses a single authority for persisted device state.

- **Source of truth:** `Device.state` in the database.
- **Only valid writers:** `DeviceStateManager` (`app/services/device_state_manager.py`) updates `Device.state`.
- **Firmware protocol contract:**
  - `state_change` events carry actual attribute values and are the only events that update `Device.state`.
  - `*_ack` events (`on_ack`, `off_ack`, `read_attr_ack`, …) contain only `ok`/`error` and report whether the firmware accepted the command. They must **not** be used to update state.
  - `command_status` events report delivery/completion/timeout and may mark a device online on `delivered`/`completed`, but must **not** mark it offline on `timeout`/`failed` (liveness belongs to pings and `state_change`) and must **not** update `Device.state`.
- **Command lifecycle:** `HubService.send_command` registers each command in `DeviceStateManager`. The pending command is resolved when a matching `state_change` arrives or when `command_status` reports a terminal status; unresolved entries are reaped after a TTL (see `DeviceStateManager.sweep_expired`).
- **Automation:** graph node executors send commands through `HubService` and read state from the in-memory cache (`HubService.get_cached_devices()`). They never write to the database directly.
- **Frontend:** the UI reflects pending commands via `pendingCommands`, but it only mutates `device.state` on `state_change` events.

## Important Notes

- All documentation and code in **English**
- **Temporary scripts and WIP files go to `.agents/` only - not tracked in git**
- Datasheets are confidential - do not commit without checking licenses
- Manufacturing files are generated outputs - use releases for distribution
