#include "zb_device_mgr.h"
#include "zb_clusters.h"

#include <string.h>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "nvs_storage.h"
#include "nvs.h"
#include "com_pipeline.h"

#include "esp_zigbee_core.h"
#include "zdo/esp_zigbee_zdo_command.h"
#include "zcl/esp_zigbee_zcl_command.h"
#include "zcl/esp_zigbee_zcl_common.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "zb_device_mgr";

static zb_device_record_t s_device_table[ZB_MAX_DEVICES];

/* Legacy NVS layout (ZB_MAX_CLUSTERS_PER_EP_LEGACY): used only to migrate
 * stored tables written before the cluster cap grew (zb_device_mgr_load). */
typedef struct {
	uint8_t  ep_id;
	uint16_t clusters[ZB_MAX_CLUSTERS_PER_EP_LEGACY];
	uint8_t  cluster_count;
	bool     supports_hs;
	bool     supports_xy;
	bool     supports_ct;
	bool     supports_color_loop;
} zb_endpoint_info_legacy_t;

typedef struct {
	uint64_t ieee_addr;
	uint16_t network_addr;
	uint8_t  device_type;
	uint8_t  power_source;
	zb_endpoint_info_legacy_t endpoints[ZB_MAX_EP_PER_DEVICE];
	uint8_t  endpoint_count;
	char     friendly_name[ZB_DEVICE_NAME_LEN];
} zb_device_record_legacy_t;

static zb_device_record_legacy_t s_legacy_table[ZB_MAX_DEVICES];
static SemaphoreHandle_t  s_mutex = NULL;
static SemaphoreHandle_t  s_interview_mutex = NULL;

typedef struct {
	uint64_t ieee_addr;
	uint16_t short_addr;
	uint8_t pending_endpoint;
} zb_interview_ctx_t;

static zb_interview_ctx_t s_interview_ctx = {0};

#define ZB_LIVENESS_NS  "zb_liveness"
#define ZB_LIVENESS_KEY "liveness_table"

/* Persist the liveness table at most this often; see zb_device_mgr_touch_last_seen. */
#define ZB_LIVENESS_PERSIST_PERIOD_MS 60000

typedef struct {
	bool    online;
	int64_t last_seen_ms;
} zb_liveness_entry_t;

static zb_liveness_entry_t s_liveness_table[ZB_MAX_DEVICES];
static int64_t s_liveness_last_persist_ms = 0;

/* Decode up to 6 little-endian bytes (u24/u48 ZCL values) into uint32. */
static uint32_t s_le_bytes(const uint8_t *data, uint8_t len)
{
	uint32_t out = 0;
	for (uint8_t i = len; i > 0; i--) {
		out = (out << 8) | data[i - 1];
	}
	return out;
}

static int s_find_device_index(uint64_t ieee)
{
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			return i;
		}
	}
	return -1;
}

static void s_save_liveness(void)
{
	nvs_storage_set_blob(ZB_LIVENESS_NS, ZB_LIVENESS_KEY,
			     s_liveness_table, sizeof(s_liveness_table));
}

static void s_load_liveness(void)
{
	size_t    len = sizeof(s_liveness_table);
	esp_err_t err = nvs_storage_get_blob(ZB_LIVENESS_NS, ZB_LIVENESS_KEY,
					     s_liveness_table, &len);
	if (err == ESP_ERR_NVS_NOT_FOUND) {
		memset(s_liveness_table, 0, sizeof(s_liveness_table));
	} else if (err != ESP_OK || len != sizeof(s_liveness_table)) {
		ESP_LOGW(TAG, "Liveness table size mismatch or read error, resetting");
		memset(s_liveness_table, 0, sizeof(s_liveness_table));
	}
}

static void zb_device_mgr_active_ep_cb(esp_zb_zdp_status_t zdo_status, uint8_t ep_count, uint8_t *ep_id_list, void *user_ctx);
static void zb_device_mgr_simple_desc_cb(esp_zb_zdp_status_t zdo_status, esp_zb_af_simple_desc_1_1_t *simple_desc, void *user_ctx);

/* -------------------------------------------------------------------------- */
/* Internal helpers                                                           */
/* -------------------------------------------------------------------------- */

typedef struct {
	uint16_t attr_id;
	uint8_t  attr_type;
} zb_report_attr_t;

/* Reportable-change defaults per attribute type. Integer controls keep the
 * historical delta of 1 (see the policy comment in zb_clusters.c); the wide
 * telemetry types report on any change. */
static const uint8_t  s_delta_u8  = 1;    /* reportable change for u8 */
static const uint16_t s_delta_u16 = 1;    /* reportable change for u16 */
static const float    s_delta_f   = 0.0f; /* reportable change for single */
static const uint8_t  s_delta_u48[6] = {0}; /* reportable change for u48 */

static const void *s_default_reportable_change(uint8_t attr_type)
{
	switch (attr_type) {
	case ESP_ZB_ZCL_ATTR_TYPE_SINGLE:
		return &s_delta_f;
	case ESP_ZB_ZCL_ATTR_TYPE_U24:
	case ESP_ZB_ZCL_ATTR_TYPE_U48:
		return s_delta_u48;
	default:
		return (attr_type == ESP_ZB_ZCL_ATTR_TYPE_U16 ||
			attr_type == ESP_ZB_ZCL_ATTR_TYPE_S16) ?
			(void *)&s_delta_u16 : (void *)&s_delta_u8;
	}
}

static void s_configure_cluster_reports(uint16_t network_addr, uint64_t ieee,
                                        uint8_t ep_id, uint16_t cluster_id)
{
	static const zb_report_attr_t on_off_attrs[] = {
		{0x0000, ESP_ZB_ZCL_ATTR_TYPE_BOOL},
	};
	static const zb_report_attr_t level_attrs[] = {
		{0x0000, ESP_ZB_ZCL_ATTR_TYPE_U8},
	};
	static const zb_report_attr_t color_attrs[] = {
		{0x0000, ESP_ZB_ZCL_ATTR_TYPE_U8},
		{0x0001, ESP_ZB_ZCL_ATTR_TYPE_U8},
		{0x0003, ESP_ZB_ZCL_ATTR_TYPE_U16},
		{0x0004, ESP_ZB_ZCL_ATTR_TYPE_U16},
		{0x0007, ESP_ZB_ZCL_ATTR_TYPE_U16},
		{0x0008, ESP_ZB_ZCL_ATTR_TYPE_U8},
	};
	/* Power meters (e.g. Aqara H2 plug): voltage/current on Electrical
	 * Measurement, energy on Metering, live power on Analog Input EP. */
	static const zb_report_attr_t em_attrs[] = {
		{0x0505, ESP_ZB_ZCL_ATTR_TYPE_U16}, /* RMS voltage, V */
		{0x0508, ESP_ZB_ZCL_ATTR_TYPE_U16}, /* RMS current, mA */
	};
	static const zb_report_attr_t metering_attrs[] = {
		{0x0000, ESP_ZB_ZCL_ATTR_TYPE_U48}, /* current summation, Wh */
	};
	static const zb_report_attr_t analog_input_attrs[] = {
		{0x0055, ESP_ZB_ZCL_ATTR_TYPE_SINGLE}, /* present value, W */
	};

	/* Xiaomi private cluster: binding enables heartbeat pushes on newer
	 * firmware generations; there is nothing to configure-report. */
	if (cluster_id == 0xFCC0) {
		zb_cluster_send_bind_req(network_addr, ieee, ep_id, cluster_id);
		return;
	}

	const zb_report_attr_t *attrs;
	size_t attr_count;
	switch (cluster_id) {
	case 0x0006:
		attrs = on_off_attrs;
		attr_count = sizeof(on_off_attrs) / sizeof(on_off_attrs[0]);
		break;
	case 0x0008:
		attrs = level_attrs;
		attr_count = sizeof(level_attrs) / sizeof(level_attrs[0]);
		break;
	case 0x0300:
		attrs = color_attrs;
		attr_count = sizeof(color_attrs) / sizeof(color_attrs[0]);
		break;
	case 0x0B04:
		attrs = em_attrs;
		attr_count = sizeof(em_attrs) / sizeof(em_attrs[0]);
		break;
	case 0x0702:
		attrs = metering_attrs;
		attr_count = sizeof(metering_attrs) / sizeof(metering_attrs[0]);
		break;
	case 0x000C:
		attrs = analog_input_attrs;
		attr_count = sizeof(analog_input_attrs) / sizeof(analog_input_attrs[0]);
		break;
	default:
		return;
	}

	zb_cluster_send_bind_req(network_addr, ieee, ep_id, cluster_id);
	for (size_t i = 0; i < attr_count; i++) {
		zb_cluster_send_configure_reporting(network_addr, ep_id, cluster_id,
						    attrs[i].attr_id, attrs[i].attr_type,
						    s_default_reportable_change(attrs[i].attr_type));
	}
}

static esp_err_t s_save_table(void)
{
	size_t      len = sizeof(s_device_table);
	esp_err_t   err = nvs_storage_set_blob("zb_devs", "device_table",
						 s_device_table, len);
	if (err != ESP_OK) {
		ESP_LOGE(TAG, "Failed to save device table: %s", esp_err_to_name(err));
	}
	return err;
}

/* -------------------------------------------------------------------------- */
/* Public API                                                                 */
/* -------------------------------------------------------------------------- */

esp_err_t zb_device_mgr_init(void)
{
	if (s_mutex != NULL) {
		return ESP_OK;
	}

	s_mutex = xSemaphoreCreateMutex();
	s_interview_mutex = xSemaphoreCreateMutex();
	if (s_mutex == NULL || s_interview_mutex == NULL) {
		return ESP_ERR_NO_MEM;
	}

	memset(s_device_table, 0, sizeof(s_device_table));
	esp_err_t err = zb_device_mgr_load();
	s_load_liveness();

	int64_t now_ms = esp_timer_get_time() / 1000;
	/* Ensure every loaded device has a liveness entry */
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr != 0ULL) {
			if (s_liveness_table[i].last_seen_ms == 0) {
				s_liveness_table[i].online = true;
				s_liveness_table[i].last_seen_ms = now_ms;
			}
		}
	}

	/* Re-interview devices that were saved without endpoints */
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr != 0ULL && s_device_table[i].endpoint_count == 0) {
			ESP_LOGI(TAG, "Re-starting interview for saved device 0x%016llX",
				 s_device_table[i].ieee_addr);
			zb_device_mgr_start_interview(s_device_table[i].ieee_addr);
		}
	}

	return err;
}

esp_err_t zb_device_mgr_add(uint64_t ieee, uint16_t nwk_addr,
                            uint8_t dev_type, uint8_t power_source)
{
	if (ieee == 0ULL) {
		return ESP_ERR_INVALID_ARG;
	}

	xSemaphoreTake(s_mutex, portMAX_DELAY);

	int free_idx = -1;
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			s_device_table[i].network_addr = nwk_addr;
			s_device_table[i].device_type  = dev_type;
			s_device_table[i].power_source = power_source;
			s_liveness_table[i].online       = true;
			s_liveness_table[i].last_seen_ms = esp_timer_get_time() / 1000;
			esp_err_t err = s_save_table();
			s_save_liveness();
			xSemaphoreGive(s_mutex);
			return err;
		}
		if (free_idx == -1 && s_device_table[i].ieee_addr == 0ULL) {
			free_idx = i;
		}
	}

	if (free_idx == -1) {
		xSemaphoreGive(s_mutex);
		return ESP_ERR_NO_MEM;
	}

	memset(&s_device_table[free_idx], 0, sizeof(zb_device_record_t));
	s_device_table[free_idx].ieee_addr    = ieee;
	s_device_table[free_idx].network_addr = nwk_addr;
	s_device_table[free_idx].device_type  = dev_type;
	s_device_table[free_idx].power_source = power_source;

	s_liveness_table[free_idx].online        = true;
	s_liveness_table[free_idx].last_seen_ms  = esp_timer_get_time() / 1000;

	esp_err_t err = s_save_table();
	s_save_liveness();
	xSemaphoreGive(s_mutex);
	return err;
}

esp_err_t zb_device_mgr_remove(uint64_t ieee)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);

	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			memset(&s_device_table[i], 0, sizeof(zb_device_record_t));
			memset(&s_liveness_table[i], 0, sizeof(zb_liveness_entry_t));
			esp_err_t err = s_save_table();
			s_save_liveness();
			xSemaphoreGive(s_mutex);
			return err;
		}
	}

	xSemaphoreGive(s_mutex);
	return ESP_ERR_NOT_FOUND;
}

/* Response handler for the fire-and-forget leave request below. The device
 * table is already cleaned up by the time this fires; only log the outcome. */
static void zb_device_mgr_leave_cb(esp_zb_zdp_status_t zdp_status, void *user_ctx)
{
	(void)user_ctx;
	ESP_LOGI(TAG, "Leave request completed, status: %d", zdp_status);
}

esp_err_t zb_device_mgr_send_leave_and_remove(uint64_t ieee)
{
	const zb_device_record_t *dev = zb_device_mgr_get(ieee);
	if (dev == NULL) {
		return ESP_ERR_NOT_FOUND;
	}
	uint16_t nwk_addr = dev->network_addr;

	/* Best-effort: ask the device to leave the network. A ghost entry
	 * (device already gone or factory-reset) will never answer, so the
	 * local table removal below must not depend on this succeeding. */
	esp_zb_ieee_addr_t ieee_addr = {0};
	memcpy(ieee_addr, &ieee, sizeof(ieee_addr));
	esp_zb_zdo_mgmt_leave_req_param_t req = {
		.device_address  = {0},
		.dst_nwk_addr    = nwk_addr,
		.remove_children = 0,
		.rejoin          = 0,
	};
	memcpy(req.device_address, &ieee, sizeof(req.device_address));

	if (!esp_zb_lock_acquire(pdMS_TO_TICKS(1000))) {
		ESP_LOGE(TAG, "Failed to acquire Zigbee lock for leave request");
		return ESP_ERR_TIMEOUT;
	}
	esp_zb_zdo_device_leave_req(&req, zb_device_mgr_leave_cb, NULL);
	esp_zb_lock_release();

	/* Drop the record and its liveness entry regardless of the device's
	 * answer, then notify the host so it can drop the matching DB row. */
	esp_err_t err = zb_device_mgr_remove(ieee);
	if (err == ESP_OK) {
		com_event_t evt = {
			.type = COM_EVT_DEVICE_LEFT,
		};
		evt.payload.device_left.ieee_addr = ieee;
		evt.payload.device_left.reason = "removed";
		com_pipeline_emit(&evt);
	}
	return err;
}

const zb_device_record_t *zb_device_mgr_get(uint64_t ieee)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);

	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			xSemaphoreGive(s_mutex);
			return &s_device_table[i];
		}
	}

	xSemaphoreGive(s_mutex);
	return NULL;
}

const zb_device_record_t *zb_device_mgr_get_by_short_addr(uint16_t short_addr)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);

	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr != 0ULL &&
		    s_device_table[i].network_addr == short_addr) {
			xSemaphoreGive(s_mutex);
			return &s_device_table[i];
		}
	}

	xSemaphoreGive(s_mutex);
	return NULL;
}

const zb_device_record_t *zb_device_mgr_get_all(uint8_t *count)
{
	if (count == NULL) {
		return NULL;
	}

	xSemaphoreTake(s_mutex, portMAX_DELAY);

	uint8_t active = 0;
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr != 0ULL) {
			active++;
		}
	}
	*count = active;

	xSemaphoreGive(s_mutex);
	return s_device_table;
}

void zb_device_mgr_on_device_join(uint16_t short_addr, uint64_t ieee_addr,
                                  uint8_t device_type, uint8_t power_source)
{
	zb_device_mgr_add(ieee_addr, short_addr, device_type, power_source);
	zb_device_mgr_start_interview(ieee_addr);

	com_event_t evt = {
		.type = COM_EVT_DEVICE_JOINED,
	};
	evt.payload.device_joined.ieee_addr = ieee_addr;
	evt.payload.device_joined.network_addr = short_addr;
	evt.payload.device_joined.device_type = device_type;
	evt.payload.device_joined.power_source = power_source;
	com_pipeline_emit(&evt);
}

void zb_device_mgr_on_device_leave(uint64_t ieee_addr)
{
	zb_device_mgr_remove(ieee_addr);

	com_event_t evt = {
		.type = COM_EVT_DEVICE_LEFT,
	};
	evt.payload.device_left.ieee_addr = ieee_addr;
	evt.payload.device_left.reason = "left";
	com_pipeline_emit(&evt);
}

esp_err_t zb_device_mgr_start_interview(uint64_t ieee)
{
	const zb_device_record_t *dev = zb_device_mgr_get(ieee);
	if (dev == NULL) {
		return ESP_ERR_NOT_FOUND;
	}

	xSemaphoreTake(s_interview_mutex, portMAX_DELAY);
	s_interview_ctx.ieee_addr = ieee;
	s_interview_ctx.short_addr = dev->network_addr;
	s_interview_ctx.pending_endpoint = 0;
	xSemaphoreGive(s_interview_mutex);

	ESP_LOGI(TAG, "Starting interview for device 0x%016llX", ieee);

	esp_zb_zdo_active_ep_req_param_t req = { .addr_of_interest = dev->network_addr };
	esp_zb_zdo_active_ep_req(&req, zb_device_mgr_active_ep_cb, NULL);
	return ESP_OK;
}

esp_err_t zb_device_mgr_reinterview(uint64_t ieee)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	int idx = s_find_device_index(ieee);
	if (idx < 0) {
		xSemaphoreGive(s_mutex);
		return ESP_ERR_NOT_FOUND;
	}
	memset(s_device_table[idx].endpoints, 0,
	       sizeof(s_device_table[idx].endpoints));
	s_device_table[idx].endpoint_count = 0;
	s_save_table();
	xSemaphoreGive(s_mutex);

	return zb_device_mgr_start_interview(ieee);
}

static void zb_device_mgr_active_ep_cb(esp_zb_zdp_status_t zdo_status, uint8_t ep_count, uint8_t *ep_id_list, void *user_ctx)
{
	(void)user_ctx;

	if (zdo_status != ESP_ZB_ZDP_STATUS_SUCCESS) {
		ESP_LOGE(TAG, "Active EP request failed, status=%d", zdo_status);
		return;
	}

	xSemaphoreTake(s_interview_mutex, portMAX_DELAY);
	uint16_t short_addr = s_interview_ctx.short_addr;
	xSemaphoreGive(s_interview_mutex);

	for (uint8_t i = 0; i < ep_count; i++) {
		esp_zb_zdo_simple_desc_req_param_t req = {
			.addr_of_interest = short_addr,
			.endpoint = ep_id_list[i]
		};
		esp_zb_zdo_simple_desc_req(&req, zb_device_mgr_simple_desc_cb, NULL);
	}
}

static void zb_device_mgr_simple_desc_cb(esp_zb_zdp_status_t zdo_status, esp_zb_af_simple_desc_1_1_t *simple_desc, void *user_ctx)
{
	(void)user_ctx;

	if (zdo_status != ESP_ZB_ZDP_STATUS_SUCCESS || simple_desc == NULL) {
		ESP_LOGE(TAG, "Simple desc request failed, status=%d", zdo_status);
		return;
	}

	xSemaphoreTake(s_interview_mutex, portMAX_DELAY);
	uint64_t ieee = s_interview_ctx.ieee_addr;
	xSemaphoreGive(s_interview_mutex);

	xSemaphoreTake(s_mutex, portMAX_DELAY);
	int dev_idx = -1;
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			dev_idx = i;
			break;
		}
	}

	if (dev_idx < 0) {
		xSemaphoreGive(s_mutex);
		ESP_LOGW(TAG, "Interview: device 0x%016llX not found", ieee);
		return;
	}

	zb_device_record_t *dev = &s_device_table[dev_idx];

	/* Check for duplicate endpoint */
	bool duplicate = false;
	for (int j = 0; j < dev->endpoint_count; j++) {
		if (dev->endpoints[j].ep_id == simple_desc->endpoint) {
			duplicate = true;
			break;
		}
	}
	if (duplicate) {
		xSemaphoreGive(s_mutex);
		ESP_LOGI(TAG, "EP %d already known for device 0x%016llX, skipping",
			 simple_desc->endpoint, ieee);
		return;
	}

	zb_endpoint_info_t *ep = NULL;
	if (dev->endpoint_count < ZB_MAX_EP_PER_DEVICE) {
		ep = &dev->endpoints[dev->endpoint_count];
		memset(ep, 0, sizeof(zb_endpoint_info_t));
		ep->ep_id = simple_desc->endpoint;

		uint8_t total_clusters = simple_desc->app_input_cluster_count +
					 simple_desc->app_output_cluster_count;
		uint8_t copy_count = (total_clusters > ZB_MAX_CLUSTERS_PER_EP)
					     ? ZB_MAX_CLUSTERS_PER_EP : total_clusters;
		for (uint8_t i = 0; i < copy_count; i++) {
			ep->clusters[i] = simple_desc->app_cluster_list[i];
		}
		ep->cluster_count = copy_count;
		dev->endpoint_count++;

		ESP_LOGI(TAG, "Added EP %d to device 0x%016llX (%d clusters)",
			 ep->ep_id, ieee, copy_count);
	} else {
		ESP_LOGW(TAG, "Device 0x%016llX EP limit reached", ieee);
	}

	uint16_t network_addr = dev->network_addr;
	uint8_t  new_ep_id    = 0;
	uint8_t  cluster_count = 0;
	uint16_t clusters[ZB_MAX_CLUSTERS_PER_EP] = {0};
	if (ep != NULL) {
		new_ep_id    = ep->ep_id;
		cluster_count = ep->cluster_count;
		memcpy(clusters, ep->clusters, sizeof(clusters));
	}

	xSemaphoreGive(s_mutex);

	/* Persist outside mutex to reduce lock time */
	s_save_table();

	/* Best-effort reporting setup for standard HA clusters on this endpoint. */
	if (ep != NULL) {
		for (uint8_t c = 0; c < cluster_count; c++) {
			s_configure_cluster_reports(network_addr, ieee, new_ep_id, clusters[c]);
		}
	}
}

void zb_device_mgr_handle_read_attr_resp(uint16_t short_addr, uint64_t ieee,
                                         uint8_t endpoint, uint16_t cluster_id,
                                         uint16_t attr_id, const void *value,
                                         uint8_t type)
{
	(void)short_addr;

	if (value == NULL) {
		return;
	}

	/* Ping uses Basic cluster; do not broadcast it as a state change. */
	if (cluster_id == ZB_PING_CLUSTER_ID) {
		return;
	}

	/* Emit state change for any read attr response */
	com_state_change_t chg = {0};
	snprintf(chg.cluster, sizeof(chg.cluster), "0x%04X", cluster_id);
	snprintf(chg.attribute, sizeof(chg.attribute), "0x%04X", attr_id);
	chg.endpoint = endpoint;

	switch (type) {
	case 0: chg.type = 2; chg.value.u_val = *(const uint8_t *)value; break;
	case 1: chg.type = 2; chg.value.u_val = *(const uint16_t *)value; break;
	case 2: chg.type = 2; chg.value.u_val = *(const uint32_t *)value; break;
	case 3: chg.type = 2; chg.value.u_val = (uint32_t)(*(const uint64_t *)value); break;
	case 4: chg.type = 0; chg.value.b_val = *(const bool *)value; break;
	case 5: chg.type = 1; chg.value.i_val = *(const int16_t *)value; break;
	case 6: chg.type = 3; chg.value.f_val = *(const float *)value; break;
	case 7: chg.type = 2; chg.value.u_val = s_le_bytes((const uint8_t *)value, 3); break;
	case 8: chg.type = 2; chg.value.u_val = s_le_bytes((const uint8_t *)value, 6); break;
	default: chg.type = 2; chg.value.u_val = 0; break;
	}
	com_pipeline_emit_state_change(ieee, &chg);
}

const zb_endpoint_info_t *zb_device_mgr_find_ep_with_cluster(uint64_t ieee,
                                                             uint16_t cluster_id)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			const zb_device_record_t *dev = &s_device_table[i];
			for (int j = 0; j < dev->endpoint_count; j++) {
				for (int k = 0; k < dev->endpoints[j].cluster_count; k++) {
					if (dev->endpoints[j].clusters[k] == cluster_id) {
						xSemaphoreGive(s_mutex);
						return &dev->endpoints[j];
					}
				}
			}
			break;
		}
	}
	xSemaphoreGive(s_mutex);
	return NULL;
}

const zb_endpoint_info_t *zb_device_mgr_get_endpoint(uint64_t ieee, uint8_t ep_id)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			const zb_device_record_t *dev = &s_device_table[i];
			for (int j = 0; j < dev->endpoint_count; j++) {
				if (dev->endpoints[j].ep_id == ep_id) {
					xSemaphoreGive(s_mutex);
					return &dev->endpoints[j];
				}
			}
			break;
		}
	}
	xSemaphoreGive(s_mutex);
	return NULL;
}

uint8_t zb_device_mgr_get_endpoint_count(uint64_t ieee)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (s_device_table[i].ieee_addr == ieee) {
			uint8_t count = s_device_table[i].endpoint_count;
			xSemaphoreGive(s_mutex);
			return count;
		}
	}
	xSemaphoreGive(s_mutex);
	return 0;
}

esp_err_t zb_device_mgr_save(void)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	esp_err_t err = s_save_table();
	xSemaphoreGive(s_mutex);
	return err;
}

esp_err_t zb_device_mgr_load(void)
{
	if (s_mutex == NULL) {
		return ESP_ERR_INVALID_STATE;
	}

	xSemaphoreTake(s_mutex, portMAX_DELAY);

	size_t    len = sizeof(s_device_table);
	esp_err_t err = nvs_storage_get_blob("zb_devs", "device_table",
					      s_device_table, &len);
	if (err == ESP_ERR_NVS_NOT_FOUND) {
		memset(s_device_table, 0, sizeof(s_device_table));
		err = ESP_OK;
	} else if (err != ESP_OK) {
		ESP_LOGE(TAG, "Failed to load device table: %s", esp_err_to_name(err));
	} else if (len != sizeof(s_device_table)) {
		/* Migrate a table written with the old 8-clusters-per-EP cap. */
		if (len == sizeof(s_legacy_table)) {
			size_t lsize = sizeof(s_legacy_table);
			esp_err_t lerr = nvs_storage_get_blob("zb_devs", "device_table",
							      s_legacy_table, &lsize);
			if (lerr == ESP_OK && lsize == len) {
				for (int i = 0; i < ZB_MAX_DEVICES; i++) {
					zb_device_record_t *dst = &s_device_table[i];
					const zb_device_record_legacy_t *src = &s_legacy_table[i];
					if (src->ieee_addr == 0ULL) {
						continue;
					}
					dst->ieee_addr    = src->ieee_addr;
					dst->network_addr = src->network_addr;
					dst->device_type  = src->device_type;
					dst->power_source = src->power_source;
					dst->endpoint_count = src->endpoint_count;
					memcpy(dst->friendly_name, src->friendly_name,
					       sizeof(dst->friendly_name));
					for (uint8_t e = 0; e < src->endpoint_count; e++) {
						zb_endpoint_info_t *dep = &dst->endpoints[e];
						const zb_endpoint_info_legacy_t *sep = &src->endpoints[e];
						dep->ep_id = sep->ep_id;
						dep->cluster_count = sep->cluster_count;
						memcpy(dep->clusters, sep->clusters,
						       sep->cluster_count * sizeof(uint16_t));
					}
				}
				s_save_table();
				ESP_LOGI(TAG, "Migrated device table from legacy layout");
				xSemaphoreGive(s_mutex);
				return ESP_OK;
			}
		}
		ESP_LOGW(TAG, "Device table size mismatch (%d vs %d), resetting",
			 (int)len, (int)sizeof(s_device_table));
		memset(s_device_table, 0, sizeof(s_device_table));
	}

	xSemaphoreGive(s_mutex);
	return err;
}

void zb_device_mgr_reconfigure_reporting(void)
{
	/*
	 * Devices already on the network keep the reporting configuration they
	 * were given at join time. After a firmware update changes the policy,
	 * re-run bind + configure reporting for every saved endpoint so they
	 * pick it up without a re-pair.
	 */
	uint8_t count = 0;

	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		zb_device_record_t rec;

		xSemaphoreTake(s_mutex, portMAX_DELAY);
		if (s_device_table[i].ieee_addr == 0ULL) {
			xSemaphoreGive(s_mutex);
			continue;
		}
		memcpy(&rec, &s_device_table[i], sizeof(rec));
		xSemaphoreGive(s_mutex);

		for (uint8_t e = 0; e < rec.endpoint_count; e++) {
			const zb_endpoint_info_t *ep = &rec.endpoints[e];
			for (uint8_t c = 0; c < ep->cluster_count; c++) {
				s_configure_cluster_reports(rec.network_addr,
							    rec.ieee_addr,
							    ep->ep_id,
							    ep->clusters[c]);
				/* Pace the burst: a dozen-plus APS frames back to
				 * back can exhaust the stack's buffer pool. */
				vTaskDelay(pdMS_TO_TICKS(150));
			}
		}
		count++;
	}
	ESP_LOGI(TAG, "Reporting reconfigured for %d saved device(s)", count);
}

void zb_device_mgr_set_online(uint64_t ieee, bool online)
{
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	int idx = s_find_device_index(ieee);
	if (idx >= 0) {
		s_liveness_table[idx].online = online;
		s_liveness_last_persist_ms = esp_timer_get_time() / 1000;
		s_save_liveness();
	}
	xSemaphoreGive(s_mutex);
}

void zb_device_mgr_touch_last_seen(uint64_t ieee)
{
	int64_t now_ms = esp_timer_get_time() / 1000;

	xSemaphoreTake(s_mutex, portMAX_DELAY);
	int idx = s_find_device_index(ieee);
	if (idx >= 0) {
		s_liveness_table[idx].online = true;
		s_liveness_table[idx].last_seen_ms = now_ms;
		/*
		 * Flash commit per report (several per second per device) runs in
		 * the Zigbee task context and wears the NVS partition. The in-memory
		 * table is authoritative while running; persist periodically.
		 */
		if (now_ms - s_liveness_last_persist_ms >=
			    ZB_LIVENESS_PERSIST_PERIOD_MS) {
			s_liveness_last_persist_ms = now_ms;
			s_save_liveness();
		}
	}
	xSemaphoreGive(s_mutex);
}

bool zb_device_mgr_is_online(uint64_t ieee)
{
	bool online = false;
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	int idx = s_find_device_index(ieee);
	if (idx >= 0) {
		online = s_liveness_table[idx].online;
	}
	xSemaphoreGive(s_mutex);
	return online;
}

int64_t zb_device_mgr_get_last_seen_ms(uint64_t ieee)
{
	int64_t last_seen = 0;
	xSemaphoreTake(s_mutex, portMAX_DELAY);
	int idx = s_find_device_index(ieee);
	if (idx >= 0) {
		last_seen = s_liveness_table[idx].last_seen_ms;
	}
	xSemaphoreGive(s_mutex);
	return last_seen;
}
