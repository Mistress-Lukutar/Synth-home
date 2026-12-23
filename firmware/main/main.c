#include <stdio.h>
#include <string.h>
#include "esp_log.h"
#include "esp_event.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "nvs_storage.h"
#include "hub_config.h"
#include "com_pipeline.h"
#include "hub_stats.h"
#include "zb_stack.h"
#include "zb_device_mgr.h"
#include "zb_clusters.h"
#include "zb_cmd_tracker.h"
#include "zb_xiaomi.h"
#include "serial_api.h"

static const char *TAG = "main";

/* Decode up to 6 little-endian bytes (u24/u48 ZCL values) into uint32. */
static uint32_t s_le_bytes(const uint8_t *data, uint8_t len)
{
	uint32_t out = 0;
	for (uint8_t i = len; i > 0; i--) {
		out = (out << 8) | data[i - 1];
	}
	return out;
}

/* Reporting policy may change between firmware builds; re-push it to every
 * saved device once the network is up so they do not need a re-pair. */
static void reporting_reconfig_task(void *arg)
{
	(void)arg;

	if (!zb_stack_wait_network_ready(30000)) {
		ESP_LOGW(TAG, "Network not ready in 30 s, skipping reporting reconfig");
		vTaskDelete(NULL);
		return;
	}
	/* Give the network a moment to settle before the ZCL burst. */
	vTaskDelay(pdMS_TO_TICKS(2000));

	/* Devices whose stored endpoints sit at the legacy cluster cap were
	 * likely truncated by the old interview; re-interview them (staggered,
	 * the interview context is single-slot) so the full cluster list,
	 * including private clusters, lands in the table. */
	uint8_t count = 0;
	const zb_device_record_t *devs = zb_device_mgr_get_all(&count);
	(void)count;
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (devs[i].ieee_addr == 0ULL) {
			continue;
		}
		bool truncated = false;
		for (uint8_t e = 0; e < devs[i].endpoint_count; e++) {
			if (devs[i].endpoints[e].cluster_count ==
			    ZB_MAX_CLUSTERS_PER_EP_LEGACY) {
				truncated = true;
				break;
			}
		}
		if (truncated) {
			ESP_LOGI(TAG, "Re-interviewing truncated device 0x%016llX",
				 (unsigned long long)devs[i].ieee_addr);
			/* Clears the stored EP list first; a plain interview
			 * would skip EPs the duplicate check already knows. */
			zb_device_mgr_reinterview(devs[i].ieee_addr);
			vTaskDelay(pdMS_TO_TICKS(3000));
		}
	}

	zb_device_mgr_reconfigure_reporting();
	vTaskDelete(NULL);
}

static void on_attribute_report(uint16_t short_addr, uint64_t ieee_addr,
                                uint8_t endpoint, uint16_t cluster_id,
                                uint16_t attr_id, const void *value,
                                uint8_t type, uint16_t size)
{
	(void)short_addr;

	zb_device_mgr_touch_last_seen(ieee_addr);

	/* Xiaomi private cluster: heartbeats are decoded into plain state
	 * changes; simple attributes of the cluster pass through as-is. */
	if (cluster_id == ZB_XIAOMI_CLUSTER_ID) {
		zb_xiaomi_handle_report(ieee_addr, endpoint, attr_id,
					(const uint8_t *)value, size);
		if (attr_id == ZB_XIAOMI_ATTR_HEARTBEAT_1 ||
		    attr_id == ZB_XIAOMI_ATTR_HEARTBEAT_2) {
			return;
		}
	}

	zb_cmd_tracker_on_report(ieee_addr, cluster_id, attr_id, value, type);

	com_state_change_t chg = {0};
	snprintf(chg.cluster, sizeof(chg.cluster), "0x%04X", cluster_id);
	snprintf(chg.attribute, sizeof(chg.attribute), "0x%04X", attr_id);
	chg.endpoint = endpoint;

	switch (type) {
	case 0: /* u8 */
		chg.type = 2; /* uint32 */
		chg.value.u_val = *(const uint8_t *)value;
		break;
	case 1: /* u16 */
		chg.type = 2; /* uint32 */
		chg.value.u_val = *(const uint16_t *)value;
		break;
	case 2: /* u32 */
		chg.type = 2; /* uint32 */
		chg.value.u_val = *(const uint32_t *)value;
		break;
	case 3: /* u64 */
		chg.type = 2; /* uint32 */
		chg.value.u_val = (uint32_t)(*(const uint64_t *)value);
		break;
	case 4: /* bool */
		chg.type = 0; /* bool */
		chg.value.b_val = *(const bool *)value;
		break;
	case 5: /* s16 */
		chg.type = 1; /* int32 */
		chg.value.i_val = *(const int16_t *)value;
		break;
	case 6: /* float */
		chg.type = 3; /* float */
		chg.value.f_val = *(const float *)value;
		break;
	case 7: /* u24 little-endian */
		chg.type = 2; /* uint32 */
		chg.value.u_val = s_le_bytes((const uint8_t *)value, 3);
		break;
	case 8: /* u48 little-endian; plugs stay far below 2^32 Wh */
		chg.type = 2; /* uint32 */
		chg.value.u_val = s_le_bytes((const uint8_t *)value, 6);
		break;
	default:
		chg.type = 2;
		chg.value.u_val = 0;
		break;
	}

	com_pipeline_emit_state_change(ieee_addr, &chg);
}

static void on_read_attr_resp(uint16_t short_addr, uint64_t ieee_addr,
                              uint8_t endpoint, uint16_t cluster_id,
                              uint16_t attr_id, const void *value,
                              uint8_t type, uint16_t size)
{
	/* Heartbeat TLV strings are decoded, not emitted raw. */
	if (cluster_id == ZB_XIAOMI_CLUSTER_ID &&
	    (attr_id == ZB_XIAOMI_ATTR_HEARTBEAT_1 ||
	     attr_id == ZB_XIAOMI_ATTR_HEARTBEAT_2)) {
		zb_device_mgr_touch_last_seen(ieee_addr);
		zb_xiaomi_handle_report(ieee_addr, endpoint, attr_id,
					(const uint8_t *)value, size);
		return;
	}

	zb_cmd_tracker_on_report(ieee_addr, cluster_id, attr_id, value, type);
	zb_device_mgr_touch_last_seen(ieee_addr);
	zb_device_mgr_handle_read_attr_resp(short_addr, ieee_addr, endpoint,
					    cluster_id, attr_id, value, type);
}

void app_main(void)
{
	/* JSON lines are newline-framed, so console logs cannot corrupt the
	 * host protocol anymore; keep stack visibility for diagnostics. */
	esp_log_level_set("*", ESP_LOG_INFO);
	ESP_LOGI(TAG, "Starting Zigbee HUB application...");

	ESP_ERROR_CHECK(nvs_storage_init());
	ESP_ERROR_CHECK(esp_event_loop_create_default());
	ESP_ERROR_CHECK(hub_config_init());
	ESP_ERROR_CHECK(hub_stats_init());
	ESP_ERROR_CHECK(com_pipeline_init());


	ESP_ERROR_CHECK(zb_stack_init());
	ESP_ERROR_CHECK(zb_device_mgr_init());
	ESP_ERROR_CHECK(zb_clusters_init());
	ESP_ERROR_CHECK(zb_cmd_tracker_init());
	zb_stack_register_callbacks(zb_device_mgr_on_device_join,
				    zb_device_mgr_on_device_leave,
				    on_attribute_report,
				    on_read_attr_resp);

	ESP_ERROR_CHECK(serial_api_init());

	BaseType_t ret = xTaskCreate(reporting_reconfig_task, "zb_reconfig",
				     8192, NULL, 4, NULL);
	if (ret != pdPASS) {
		ESP_LOGW(TAG, "Failed to start reporting reconfig task");
	}

	ESP_LOGI(TAG, "Zigbee HUB fully initialized");
}
