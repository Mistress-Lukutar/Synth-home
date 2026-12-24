#include "serial_api.h"
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "driver/usb_serial_jtag.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "cJSON.h"

#include "zb_device_mgr.h"
#include "zb_clusters.h"
#include "zb_stack.h"
#include "com_pipeline.h"
#include "color_utils.h"
#include "hub_stats.h"

static const char *TAG = "serial_api";

/*
 * Transport layout (stability rework):
 *
 *   USB Serial/JTAG driver (RX ring buffer 2048 B, ISR-fed)
 *     -> rx_task:      line assembly + JSON parse, never blocks on Zigbee
 *     -> cmd queue 16: serial_cmd_msg_t (parsed cJSON tree)
 *     -> worker task:  executes commands (takes the Zigbee lock)
 *     -> tx queue 64:  serialized JSON lines (char*)
 *     -> tx_task:      printf under the stdout mutex
 *
 * The log console stays in no-driver mode; JSON and ESP_LOG output both go
 * through the same vfs write path, so whole lines remain atomic and the
 * newline-framed host parser only ever sees complete lines.
 */
#define SERIAL_RX_RING_BYTES  2048
#define SERIAL_TX_RING_BYTES  256 /* unused: JSON TX goes through stdio */
#define SERIAL_CMD_QUEUE_LEN  16
#define SERIAL_TX_QUEUE_LEN   64
#define SERIAL_LINE_MAX       512
/* 5 KB: the worker runs ZBOSS send paths (frame build, cJSON trees for
 * device_list) that need more headroom than a bare console task. */
#define SERIAL_TASK_STACK     5120

#define MAX_PENDING_PINGS 32

typedef struct {
	bool     active;
	char     corr_id[COM_CORR_ID_LEN];
	uint64_t ieee;
} pending_ping_t;

typedef struct {
	cJSON *root; /* parsed command tree, owned by the worker */
} serial_cmd_msg_t;

static pending_ping_t s_pending_pings[MAX_PENDING_PINGS];

static SemaphoreHandle_t s_stdout_mutex = NULL;
static QueueHandle_t s_cmd_queue = NULL;
static QueueHandle_t s_tx_queue = NULL;
static TaskHandle_t s_rx_task_handle = NULL;
static TaskHandle_t s_worker_task_handle = NULL;
static TaskHandle_t s_tx_task_handle = NULL;

/* Forward declarations */
static void send_json_line(cJSON *root);
static void handle_rx_line(char *line);

/* -------------------------------------------------------------------------- */
/* Helpers                                                                    */
/* -------------------------------------------------------------------------- */

static uint64_t parse_ieee(const char *str)
{
	return strtoull(str, NULL, 0);
}

static void register_pending_ping(const char *corr_id, uint64_t ieee)
{
	if (!corr_id) {
		return;
	}
	for (int i = 0; i < MAX_PENDING_PINGS; i++) {
		if (!s_pending_pings[i].active) {
			s_pending_pings[i].active = true;
			s_pending_pings[i].ieee = ieee;
			strncpy(s_pending_pings[i].corr_id, corr_id, COM_CORR_ID_LEN - 1);
			s_pending_pings[i].corr_id[COM_CORR_ID_LEN - 1] = '\0';
			return;
		}
	}
	ESP_LOGW(TAG, "Pending ping table full");
}

static pending_ping_t *find_pending_ping(const char *corr_id)
{
	if (!corr_id) {
		return NULL;
	}
	for (int i = 0; i < MAX_PENDING_PINGS; i++) {
		if (s_pending_pings[i].active &&
		    strcmp(s_pending_pings[i].corr_id, corr_id) == 0) {
			return &s_pending_pings[i];
		}
	}
	return NULL;
}

static void clear_pending_ping(pending_ping_t *ping)
{
	if (ping) {
		ping->active = false;
		ping->corr_id[0] = '\0';
		ping->ieee = 0ULL;
	}
}

static void emit_ping_result(uint64_t ieee, const char *corr_id, bool online)
{
	cJSON *root = cJSON_CreateObject();
	cJSON_AddStringToObject(root, "evt", "ping_result");
	char ieee_str[32];
	snprintf(ieee_str, sizeof(ieee_str), "0x%016llX", (unsigned long long)ieee);
	cJSON_AddStringToObject(root, "ieee", ieee_str);
	if (corr_id) {
		cJSON_AddStringToObject(root, "correlation_id", corr_id);
	}
	cJSON_AddBoolToObject(root, "online", online);
	send_json_line(root);
	cJSON_Delete(root);
}

static void send_json_line(cJSON *root)
{
	char *out = cJSON_PrintUnformatted(root);
	if (!out) {
		return;
	}
	if (s_tx_queue == NULL || xQueueSend(s_tx_queue, &out, 0) != pdTRUE) {
		ESP_LOGW(TAG, "TX queue full, JSON line dropped");
		hub_stats_inc(HUB_STATS_TX_DROPPED);
		cJSON_free(out);
	}
}

static void send_simple_error(const char *message)
{
	cJSON *err = cJSON_CreateObject();
	cJSON_AddStringToObject(err, "evt", "error");
	cJSON_AddStringToObject(err, "message", message);
	send_json_line(err);
	cJSON_Delete(err);
}

/* Error answer that echoes the caller's correlation_id so the host does not
 * wait for a TTL on a command the firmware refused outright. */
static void send_error_corr(const char *message, const char *corr_id)
{
	cJSON *err = cJSON_CreateObject();
	cJSON_AddStringToObject(err, "evt", "error");
	cJSON_AddStringToObject(err, "message", message);
	if (corr_id && corr_id[0] != '\0') {
		cJSON_AddStringToObject(err, "correlation_id", corr_id);
	}
	send_json_line(err);
	cJSON_Delete(err);
}

/* -------------------------------------------------------------------------- */
/* Command handlers (worker task context)                                     */
/* -------------------------------------------------------------------------- */

static void handle_list(void)
{
	uint8_t count = 0;
	const zb_device_record_t *devs = zb_device_mgr_get_all(&count);
	cJSON *root = cJSON_CreateObject();
	cJSON_AddStringToObject(root, "evt", "device_list");
	cJSON *arr = cJSON_CreateArray();
	for (int i = 0; i < ZB_MAX_DEVICES; i++) {
		if (devs[i].ieee_addr != 0ULL) {
			cJSON *obj = cJSON_CreateObject();
			char ieee_str[32];
			snprintf(ieee_str, sizeof(ieee_str), "0x%016llX", (unsigned long long)devs[i].ieee_addr);
			cJSON_AddStringToObject(obj, "ieee_addr", ieee_str);
			cJSON_AddNumberToObject(obj, "network_addr", devs[i].network_addr);
			cJSON_AddBoolToObject(obj, "online", zb_device_mgr_is_online(devs[i].ieee_addr));
			cJSON_AddNumberToObject(obj, "last_seen_ms", zb_device_mgr_get_last_seen_ms(devs[i].ieee_addr));
			cJSON_AddNumberToObject(obj, "endpoint_count", devs[i].endpoint_count);
			cJSON *eps = cJSON_CreateArray();
			for (uint8_t e = 0; e < devs[i].endpoint_count; e++) {
				cJSON *ep_obj = cJSON_CreateObject();
				cJSON_AddNumberToObject(ep_obj, "id", devs[i].endpoints[e].ep_id);
				cJSON *cl_arr = cJSON_CreateArray();
				for (uint8_t c = 0; c < devs[i].endpoints[e].cluster_count; c++) {
					cJSON_AddItemToArray(cl_arr, cJSON_CreateNumber(devs[i].endpoints[e].clusters[c]));
				}
				cJSON_AddItemToObject(ep_obj, "clusters", cl_arr);
				cJSON_AddItemToArray(eps, ep_obj);
			}
			cJSON_AddItemToObject(obj, "endpoints", eps);
			cJSON_AddItemToArray(arr, obj);
		}
	}
	cJSON_AddItemToObject(root, "devices", arr);
	hub_stats_add_json(root);
	send_json_line(root);
	cJSON_Delete(root);
}

static void ack_cmd(const char *evt_name, const char *ieee_str, esp_err_t err,
                    const char *corr_id)
{
	cJSON *root = cJSON_CreateObject();
	cJSON_AddStringToObject(root, "evt", evt_name);
	cJSON_AddStringToObject(root, "ieee", ieee_str ? ieee_str : "");
	cJSON_AddBoolToObject(root, "ok", err == ESP_OK);
	if (corr_id && corr_id[0] != '\0') {
		cJSON_AddStringToObject(root, "correlation_id", corr_id);
	}
	if (err != ESP_OK) {
		cJSON_AddStringToObject(root, "error", esp_err_to_name(err));
	}
	send_json_line(root);
	cJSON_Delete(root);
}

/*
 * A command with a missing or ill-typed payload field used to be dropped
 * silently, leaving the caller's pending correlation_id unresolved forever.
 * Answer with a negative ack instead.
 */
static void ack_missing_field(const char *evt_name, const char *ieee_str,
                              const char *corr_id, const char *field)
{
	cJSON *root = cJSON_CreateObject();
	cJSON_AddStringToObject(root, "evt", evt_name);
	cJSON_AddStringToObject(root, "ieee", ieee_str ? ieee_str : "");
	cJSON_AddBoolToObject(root, "ok", false);
	if (corr_id && corr_id[0] != '\0') {
		cJSON_AddStringToObject(root, "correlation_id", corr_id);
	}
	cJSON_AddStringToObject(root, "error", "INVALID_ARG");
	char msg[64];
	snprintf(msg, sizeof(msg), "missing or invalid '%s'", field);
	cJSON_AddStringToObject(root, "message", msg);
	send_json_line(root);
	cJSON_Delete(root);
}

static void handle_on(const char *ieee_str, uint8_t ep_id, const char *corr_id)
{
	ESP_LOGD(TAG, "handle_on %s ep=%u", ieee_str, ep_id);
	uint64_t ieee = parse_ieee(ieee_str);
	esp_err_t err = zb_cluster_send_on_off(ieee, ZB_CMD_ON_OFF_ON, corr_id, ep_id);
	ack_cmd("on_ack", ieee_str, err, corr_id);
}

static void handle_off(const char *ieee_str, uint8_t ep_id, const char *corr_id)
{
	ESP_LOGD(TAG, "handle_off %s ep=%u", ieee_str, ep_id);
	uint64_t ieee = parse_ieee(ieee_str);
	esp_err_t err = zb_cluster_send_on_off(ieee, ZB_CMD_ON_OFF_OFF, corr_id, ep_id);
	ack_cmd("off_ack", ieee_str, err, corr_id);
}

static void handle_toggle(const char *ieee_str, uint8_t ep_id, const char *corr_id)
{
	ESP_LOGD(TAG, "handle_toggle %s ep=%u", ieee_str, ep_id);
	uint64_t ieee = parse_ieee(ieee_str);
	esp_err_t err = zb_cluster_send_on_off(ieee, ZB_CMD_ON_OFF_TOGGLE, corr_id, ep_id);
	ack_cmd("toggle_ack", ieee_str, err, corr_id);
}

static void handle_level(const char *ieee_str, uint8_t level,
                           uint16_t transition, uint8_t ep_id, bool with_on_off,
                           const char *corr_id)
{
	ESP_LOGD(TAG, "handle_level %s -> %d trans=%u ep=%u on_off=%d",
		 ieee_str, level, transition, ep_id, with_on_off);
	uint64_t ieee = parse_ieee(ieee_str);
	esp_err_t err = zb_cluster_send_level(ieee, level, transition, corr_id,
					      ep_id, with_on_off);
	ack_cmd("level_ack", ieee_str, err, corr_id);
}

static void handle_color(const char *ieee_str, const char *hex,
                           const char *mode, uint16_t transition, uint8_t ep_id,
                           const char *corr_id)
{
	ESP_LOGD(TAG, "handle_color %s -> %s mode=%s trans=%u ep=%u",
		 ieee_str, hex, mode ? mode : "null", transition, ep_id);
	uint64_t ieee = parse_ieee(ieee_str);

	const zb_endpoint_info_t *ep = NULL;
	if (ep_id != 0) {
		ep = zb_device_mgr_get_endpoint(ieee, ep_id);
	} else {
		ep = zb_device_mgr_find_ep_with_cluster(ieee, 0x0300);
	}
	if (!ep) {
		ack_cmd("color_ack", ieee_str, ESP_ERR_NOT_FOUND, corr_id);
		return;
	}

	uint8_t r, g, b;
	if (!color_utils_hex_to_rgb(hex, &r, &g, &b)) {
		ack_cmd("color_ack", ieee_str, ESP_ERR_INVALID_ARG, corr_id);
		return;
	}

	esp_err_t err = ESP_ERR_INVALID_ARG;
	if (mode && strcmp(mode, "hs") == 0) {
		uint8_t h, s;
		color_utils_rgb_to_hsv(r, g, b, &h, &s);
		err = zb_cluster_send_color_hs(ieee, h, s, transition, corr_id, ep->ep_id);
	} else if (mode && strcmp(mode, "xy") == 0) {
		uint16_t x, y;
		color_utils_rgb_to_xy(r, g, b, &x, &y);
		err = zb_cluster_send_color_xy(ieee, x, y, transition, corr_id, ep->ep_id);
	}
	ack_cmd("color_ack", ieee_str, err, corr_id);
}

static void handle_color_ct(const char *ieee_str, uint16_t mireds,
                              uint16_t transition, uint8_t ep_id,
                              const char *corr_id)
{
	ESP_LOGD(TAG, "handle_color_ct %s -> %u trans=%u ep=%u",
		 ieee_str, mireds, transition, ep_id);
	uint64_t ieee = parse_ieee(ieee_str);

	const zb_endpoint_info_t *ep = NULL;
	if (ep_id != 0) {
		ep = zb_device_mgr_get_endpoint(ieee, ep_id);
	} else {
		ep = zb_device_mgr_find_ep_with_cluster(ieee, 0x0300);
	}
	if (!ep) {
		ack_cmd("color_ct_ack", ieee_str, ESP_ERR_NOT_FOUND, corr_id);
		return;
	}

	esp_err_t err = zb_cluster_send_color_ct(ieee, mireds, transition, corr_id, ep->ep_id);
	ack_cmd("color_ct_ack", ieee_str, err, corr_id);
}

/* -------------------------------------------------------------------------- */
/* Groupcast handlers: an optional "group" field on on/off/toggle/level/     */
/* color/color_ct routes the command to a 16-bit group address. Members do   */
/* not answer a groupcast, so the ack only reports stack acceptance.         */
/* -------------------------------------------------------------------------- */

static void group_label(char *buf, size_t len, uint16_t group_id)
{
	snprintf(buf, len, "group:%u", group_id);
}

static void handle_on_off_group(uint16_t group_id, uint8_t cmd_id,
				const char *corr_id)
{
	char lbl[32];
	group_label(lbl, sizeof(lbl), group_id);
	const char *evt = "toggle_ack";
	if (cmd_id == ZB_CMD_ON_OFF_ON) {
		evt = "on_ack";
	} else if (cmd_id == ZB_CMD_ON_OFF_OFF) {
		evt = "off_ack";
	}
	esp_err_t err = zb_cluster_send_on_off_group(group_id, cmd_id, corr_id);
	ack_cmd(evt, lbl, err, corr_id);
}

static void handle_level_group(uint16_t group_id, uint8_t level,
			       uint16_t transition, bool with_on_off,
			       const char *corr_id)
{
	char lbl[32];
	group_label(lbl, sizeof(lbl), group_id);
	esp_err_t err = zb_cluster_send_level_group(group_id, level, transition,
						    corr_id, with_on_off);
	ack_cmd("level_ack", lbl, err, corr_id);
}

static void handle_color_group(uint16_t group_id, const char *hex,
			       const char *mode, uint16_t transition,
			       const char *corr_id)
{
	char lbl[32];
	group_label(lbl, sizeof(lbl), group_id);
	uint8_t r, g, b;
	if (!color_utils_hex_to_rgb(hex, &r, &g, &b)) {
		ack_cmd("color_ack", lbl, ESP_ERR_INVALID_ARG, corr_id);
		return;
	}
	esp_err_t err = ESP_ERR_INVALID_ARG;
	if (mode && strcmp(mode, "hs") == 0) {
		uint8_t h, s;
		color_utils_rgb_to_hsv(r, g, b, &h, &s);
		err = zb_cluster_send_color_hs_group(group_id, h, s, transition, corr_id);
	} else if (mode && strcmp(mode, "xy") == 0) {
		uint16_t x, y;
		color_utils_rgb_to_xy(r, g, b, &x, &y);
		err = zb_cluster_send_color_xy_group(group_id, x, y, transition, corr_id);
	}
	ack_cmd("color_ack", lbl, err, corr_id);
}

static void handle_color_ct_group(uint16_t group_id, uint16_t mireds,
				  uint16_t transition, const char *corr_id)
{
	char lbl[32];
	group_label(lbl, sizeof(lbl), group_id);
	esp_err_t err = zb_cluster_send_color_ct_group(group_id, mireds, transition, corr_id);
	ack_cmd("color_ct_ack", lbl, err, corr_id);
}

/* Raw ZCL command to one device, used for group membership management
 * (Add/Remove Group on cluster 0x0004). payload_hex is an even-length hex
 * string, empty or absent means no payload. */
static void handle_zcl_cmd(const char *ieee_str, uint8_t ep_id,
			   const char *cluster_str, int cmd_id,
			   const char *payload_hex, const char *corr_id)
{
	uint64_t ieee = parse_ieee(ieee_str);
	const zb_device_record_t *dev = zb_device_mgr_get(ieee);
	if (!dev) {
		ack_cmd("zcl_cmd_ack", ieee_str, ESP_ERR_NOT_FOUND, corr_id);
		return;
	}
	uint16_t cluster_id = (uint16_t)strtoul(cluster_str, NULL, 0);
	uint8_t payload[64];
	uint8_t plen = 0;
	if (payload_hex && payload_hex[0] != '\0') {
		size_t hlen = strlen(payload_hex);
		if (hlen > sizeof(payload) * 2 || (hlen % 2) != 0) {
			ack_cmd("zcl_cmd_ack", ieee_str, ESP_ERR_INVALID_ARG, corr_id);
			return;
		}
		for (size_t i = 0; i < hlen; i += 2) {
			char byte[3] = {payload_hex[i], payload_hex[i + 1], 0};
			payload[plen++] = (uint8_t)strtol(byte, NULL, 16);
		}
	}
	esp_err_t err = zb_stack_send_zcl_cmd(dev->network_addr, ep_id, cluster_id,
					      (uint8_t)cmd_id,
					      plen ? payload : NULL, plen);
	ack_cmd("zcl_cmd_ack", ieee_str, err, corr_id);
}

static void handle_read_attr(const char *ieee_str, uint8_t ep_id,
                             const char *cluster_str, const char *attr_str,
                             const char *corr_id)
{
	ESP_LOGD(TAG, "handle_read_attr %s ep=%u cluster=%s attr=%s",
		 ieee_str, ep_id, cluster_str, attr_str);
	uint64_t ieee = parse_ieee(ieee_str);
	uint16_t cluster_id = (uint16_t)strtoul(cluster_str, NULL, 0);
	uint16_t attr_id = (uint16_t)strtoul(attr_str, NULL, 0);
	esp_err_t err = zb_cluster_read_attr(ieee, ep_id, cluster_id, attr_id, corr_id);
	ack_cmd("read_attr_ack", ieee_str, err, corr_id);
}

static void handle_read_attrs(const char *ieee_str, uint8_t ep_id,
                              const char *cluster_str, cJSON *attrs_arr,
                              const char *corr_id)
{
	ESP_LOGD(TAG, "handle_read_attrs %s ep=%u cluster=%s n=%d",
		 ieee_str, ep_id, cluster_str, cJSON_GetArraySize(attrs_arr));

	uint16_t attr_ids[ZB_READ_ATTRS_MAX];
	uint8_t count = 0;
	cJSON *item = NULL;
	cJSON_ArrayForEach(item, attrs_arr) {
		if (!cJSON_IsString(item) || count >= ZB_READ_ATTRS_MAX) {
			break;
		}
		attr_ids[count++] = (uint16_t)strtoul(item->valuestring, NULL, 0);
	}

	uint64_t ieee = parse_ieee(ieee_str);
	uint16_t cluster_id = (uint16_t)strtoul(cluster_str, NULL, 0);
	esp_err_t err;
	if (count == 0) {
		err = ESP_ERR_INVALID_ARG;
	} else {
		err = zb_cluster_read_attrs(ieee, ep_id, cluster_id, attr_ids,
					    count, corr_id);
	}
	ack_cmd("read_attr_ack", ieee_str, err, corr_id);
}

static void handle_permit(uint8_t duration)
{
	esp_err_t err = zb_stack_permit_join(duration);
	cJSON *root = cJSON_CreateObject();
	cJSON_AddStringToObject(root, "evt", "permit_join");
	cJSON_AddNumberToObject(root, "duration", duration);
	cJSON_AddBoolToObject(root, "ok", err == ESP_OK);
	send_json_line(root);
	cJSON_Delete(root);
}

static void handle_remove(const char *ieee_str, const char *corr_id)
{
	ESP_LOGI(TAG, "handle_remove %s", ieee_str);
	uint64_t ieee = parse_ieee(ieee_str);
	esp_err_t err = zb_device_mgr_send_leave_and_remove(ieee);
	ack_cmd("remove_ack", ieee_str, err, corr_id);
}

static void handle_reinterview(const char *ieee_str, const char *corr_id)
{
	ESP_LOGI(TAG, "handle_reinterview %s", ieee_str);
	uint64_t ieee = parse_ieee(ieee_str);
	esp_err_t err = zb_device_mgr_reinterview(ieee);
	ack_cmd("interview_ack", ieee_str, err, corr_id);
}

static void handle_ping(const char *ieee_str, const char *corr_id)
{
	ESP_LOGD(TAG, "handle_ping %s", ieee_str);
	uint64_t ieee = parse_ieee(ieee_str);
	register_pending_ping(corr_id, ieee);
	esp_err_t err = zb_cluster_ping(ieee, corr_id);
	if (err != ESP_OK) {
		clear_pending_ping(find_pending_ping(corr_id));
		emit_ping_result(ieee, corr_id, false);
	}
}

/* -------------------------------------------------------------------------- */
/* Command dispatch (worker task)                                             */
/* -------------------------------------------------------------------------- */

static void dispatch_command(cJSON *root)
{
	const char *cmd_str = "";
	cJSON *cmd = cJSON_GetObjectItem(root, "cmd");
	if (cJSON_IsString(cmd)) {
		cmd_str = cmd->valuestring;
	}

	const char *corr_id = NULL;
	cJSON *corr_item = cJSON_GetObjectItem(root, "correlation_id");
	if (cJSON_IsString(corr_item)) {
		corr_id = corr_item->valuestring;
	}

	uint8_t ep_id = 0;
	cJSON *ep_item = cJSON_GetObjectItem(root, "endpoint");
	if (cJSON_IsNumber(ep_item)) {
		ep_id = (uint8_t)ep_item->valuedouble;
	}

	uint16_t transition = 10; /* 1 second default */
	cJSON *trans_item = cJSON_GetObjectItem(root, "transition");
	if (cJSON_IsNumber(trans_item)) {
		transition = (uint16_t)trans_item->valuedouble;
	}

	if (strcmp(cmd_str, "list") == 0) {
		handle_list();
	} else if (strcmp(cmd_str, "on") == 0) {
		cJSON *grp = cJSON_GetObjectItem(root, "group");
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		if (cJSON_IsNumber(grp)) handle_on_off_group((uint16_t)grp->valuedouble, ZB_CMD_ON_OFF_ON, corr_id);
		else if (cJSON_IsString(ieee)) handle_on(ieee->valuestring, ep_id, corr_id);
		else ack_missing_field("on_ack", NULL, corr_id, "ieee");
	} else if (strcmp(cmd_str, "off") == 0) {
		cJSON *grp = cJSON_GetObjectItem(root, "group");
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		if (cJSON_IsNumber(grp)) handle_on_off_group((uint16_t)grp->valuedouble, ZB_CMD_ON_OFF_OFF, corr_id);
		else if (cJSON_IsString(ieee)) handle_off(ieee->valuestring, ep_id, corr_id);
		else ack_missing_field("off_ack", NULL, corr_id, "ieee");
	} else if (strcmp(cmd_str, "toggle") == 0) {
		cJSON *grp = cJSON_GetObjectItem(root, "group");
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		if (cJSON_IsNumber(grp)) handle_on_off_group((uint16_t)grp->valuedouble, ZB_CMD_ON_OFF_TOGGLE, corr_id);
		else if (cJSON_IsString(ieee)) handle_toggle(ieee->valuestring, ep_id, corr_id);
		else ack_missing_field("toggle_ack", NULL, corr_id, "ieee");
	} else if (strcmp(cmd_str, "level") == 0) {
		cJSON *grp = cJSON_GetObjectItem(root, "group");
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *lvl = cJSON_GetObjectItem(root, "level");
		cJSON *woo = cJSON_GetObjectItem(root, "with_on_off");
		if (cJSON_IsNumber(grp)) {
			if (cJSON_IsNumber(lvl)) {
				handle_level_group((uint16_t)grp->valuedouble,
						   (uint8_t)lvl->valuedouble, transition,
						   cJSON_IsTrue(woo), corr_id);
			} else {
				ack_missing_field("level_ack", NULL, corr_id, "level");
			}
		} else if (cJSON_IsString(ieee) && cJSON_IsNumber(lvl)) {
			handle_level(ieee->valuestring, (uint8_t)lvl->valuedouble,
				     transition, ep_id, cJSON_IsTrue(woo), corr_id);
		} else {
			ack_missing_field("level_ack",
					  cJSON_IsString(ieee) ? ieee->valuestring : NULL,
					  corr_id, "level");
		}
	} else if (strcmp(cmd_str, "color") == 0) {
		cJSON *grp = cJSON_GetObjectItem(root, "group");
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *hex = cJSON_GetObjectItem(root, "hex");
		cJSON *mode = cJSON_GetObjectItem(root, "mode");
		if (cJSON_IsNumber(grp)) {
			if (cJSON_IsString(hex) && cJSON_IsString(mode)) {
				handle_color_group((uint16_t)grp->valuedouble,
						   hex->valuestring, mode->valuestring,
						   transition, corr_id);
			} else {
				ack_missing_field("color_ack", NULL, corr_id,
						  cJSON_IsString(hex) ? "mode" : "hex");
			}
		} else if (cJSON_IsString(ieee) && cJSON_IsString(hex) && cJSON_IsString(mode)) {
			handle_color(ieee->valuestring, hex->valuestring,
				     mode->valuestring, transition, ep_id, corr_id);
		} else {
			ack_missing_field("color_ack",
					  cJSON_IsString(ieee) ? ieee->valuestring : NULL,
					  corr_id, cJSON_IsString(hex) ? "mode" : "hex");
		}
	} else if (strcmp(cmd_str, "color_ct") == 0) {
		cJSON *grp = cJSON_GetObjectItem(root, "group");
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *ct = cJSON_GetObjectItem(root, "ct");
		if (cJSON_IsNumber(grp)) {
			if (cJSON_IsNumber(ct)) {
				handle_color_ct_group((uint16_t)grp->valuedouble,
						      (uint16_t)ct->valuedouble,
						      transition, corr_id);
			} else {
				ack_missing_field("color_ct_ack", NULL, corr_id, "ct");
			}
		} else if (cJSON_IsString(ieee) && cJSON_IsNumber(ct)) {
			handle_color_ct(ieee->valuestring,
					(uint16_t)ct->valuedouble, transition, ep_id, corr_id);
		} else {
			ack_missing_field("color_ct_ack",
					  cJSON_IsString(ieee) ? ieee->valuestring : NULL,
					  corr_id, "ct");
		}
	} else if (strcmp(cmd_str, "zcl_cmd") == 0) {
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *cluster = cJSON_GetObjectItem(root, "cluster");
		cJSON *cmd_item = cJSON_GetObjectItem(root, "cmd_id");
		cJSON *payload = cJSON_GetObjectItem(root, "payload_hex");
		if (cJSON_IsString(ieee) && cJSON_IsString(cluster) &&
		    cJSON_IsNumber(cmd_item)) {
			handle_zcl_cmd(ieee->valuestring, ep_id, cluster->valuestring,
				       (int)cmd_item->valuedouble,
				       cJSON_IsString(payload) ? payload->valuestring : NULL,
				       corr_id);
		} else {
			ack_missing_field("zcl_cmd_ack", NULL, corr_id,
					  "ieee/cluster/cmd_id");
		}
	} else if (strcmp(cmd_str, "read_attr") == 0) {
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *cluster = cJSON_GetObjectItem(root, "cluster");
		cJSON *attr = cJSON_GetObjectItem(root, "attribute");
		if (cJSON_IsString(ieee) && cJSON_IsString(cluster) && cJSON_IsString(attr)) {
			handle_read_attr(ieee->valuestring, ep_id,
					 cluster->valuestring, attr->valuestring, corr_id);
		} else {
			ack_missing_field("read_attr_ack",
					  cJSON_IsString(ieee) ? ieee->valuestring : NULL,
					  corr_id,
					  cJSON_IsString(cluster) ? "attribute" : "cluster");
		}
	} else if (strcmp(cmd_str, "read_attrs") == 0) {
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *cluster = cJSON_GetObjectItem(root, "cluster");
		cJSON *attrs = cJSON_GetObjectItem(root, "attributes");
		if (cJSON_IsString(ieee) && cJSON_IsString(cluster) &&
		    cJSON_IsArray(attrs)) {
			handle_read_attrs(ieee->valuestring, ep_id,
					  cluster->valuestring, attrs, corr_id);
		} else {
			ack_missing_field("read_attr_ack",
					  cJSON_IsString(ieee) ? ieee->valuestring : NULL,
					  corr_id, "attributes");
		}
	} else if (strcmp(cmd_str, "ping") == 0) {
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		cJSON *corr = cJSON_GetObjectItem(root, "correlation_id");
		if (cJSON_IsString(ieee)) {
			handle_ping(ieee->valuestring,
				    cJSON_IsString(corr) ? corr->valuestring : NULL);
		} else {
			send_error_corr("missing or invalid 'ieee'", corr_id);
		}
	} else if (strcmp(cmd_str, "permit") == 0) {
		cJSON *dur = cJSON_GetObjectItem(root, "duration");
		if (cJSON_IsNumber(dur)) {
			handle_permit((uint8_t)dur->valuedouble);
		} else {
			send_error_corr("missing or invalid 'duration'", corr_id);
		}
	} else if (strcmp(cmd_str, "remove") == 0) {
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		if (cJSON_IsString(ieee)) handle_remove(ieee->valuestring, corr_id);
		else ack_missing_field("remove_ack", NULL, corr_id, "ieee");
	} else if (strcmp(cmd_str, "reinterview") == 0) {
		cJSON *ieee = cJSON_GetObjectItem(root, "ieee");
		if (cJSON_IsString(ieee)) handle_reinterview(ieee->valuestring, corr_id);
		else ack_missing_field("interview_ack", NULL, corr_id, "ieee");
	} else {
		send_simple_error("unknown_cmd");
	}
}

/* -------------------------------------------------------------------------- */
/* Event subscriber (com_pipeline task)                                       */
/* -------------------------------------------------------------------------- */

static void serial_event_handler(const com_event_t *evt, void *user_data)
{
	(void)user_data;
	cJSON *root = cJSON_CreateObject();
	bool suppress_json = false;

	switch (evt->type) {
	case COM_EVT_CONNECTED:
		cJSON_AddStringToObject(root, "evt", "connected");
		break;
	case COM_EVT_DEVICE_JOINED: {
		cJSON_AddStringToObject(root, "evt", "device_joined");
		char ieee_str[32];
		snprintf(ieee_str, sizeof(ieee_str), "0x%016llX", (unsigned long long)evt->payload.device_joined.ieee_addr);
		cJSON_AddStringToObject(root, "ieee_addr", ieee_str);
		cJSON_AddNumberToObject(root, "network_addr", evt->payload.device_joined.network_addr);
		cJSON_AddNumberToObject(root, "device_type", evt->payload.device_joined.device_type);
		break;
	}
	case COM_EVT_DEVICE_LEFT: {
		cJSON_AddStringToObject(root, "evt", "device_left");
		char ieee_str[32];
		snprintf(ieee_str, sizeof(ieee_str), "0x%016llX", (unsigned long long)evt->payload.device_left.ieee_addr);
		cJSON_AddStringToObject(root, "ieee_addr", ieee_str);
		break;
	}
	case COM_EVT_STATE_CHANGE: {
		cJSON_AddStringToObject(root, "evt", "state_change");
		char ieee_str[32];
		snprintf(ieee_str, sizeof(ieee_str), "0x%016llX", (unsigned long long)evt->payload.state_change.ieee_addr);
		cJSON_AddStringToObject(root, "ieee_addr", ieee_str);
		cJSON_AddNumberToObject(root, "num_changes", evt->payload.state_change.num_changes);
		cJSON *changes = cJSON_CreateArray();
		if (changes) {
			for (uint8_t i = 0; i < evt->payload.state_change.num_changes; i++) {
				cJSON *item = cJSON_CreateObject();
				if (item) {
					cJSON_AddStringToObject(item, "cluster", evt->payload.state_change.changes[i].cluster);
					cJSON_AddStringToObject(item, "attribute", evt->payload.state_change.changes[i].attribute);
					cJSON_AddNumberToObject(item, "endpoint", evt->payload.state_change.changes[i].endpoint);
					switch (evt->payload.state_change.changes[i].type) {
					case 0: cJSON_AddBoolToObject(item, "value", evt->payload.state_change.changes[i].value.b_val); break;
					case 1: cJSON_AddNumberToObject(item, "value", evt->payload.state_change.changes[i].value.i_val); break;
					case 2: cJSON_AddNumberToObject(item, "value", evt->payload.state_change.changes[i].value.u_val); break;
					case 3: cJSON_AddNumberToObject(item, "value", evt->payload.state_change.changes[i].value.f_val); break;
					default: cJSON_AddNullToObject(item, "value"); break;
					}
					cJSON_AddItemToArray(changes, item);
				}
			}
			cJSON_AddItemToObject(root, "changes", changes);
		}
		break;
	}
	case COM_EVT_COMMAND_FAILED: {
		cJSON_AddStringToObject(root, "evt", "command_failed");
		cJSON_AddStringToObject(root, "correlation_id", evt->payload.command_failed.correlation_id);
		cJSON_AddStringToObject(root, "error", evt->payload.command_failed.error);
		cJSON_AddStringToObject(root, "message", evt->payload.command_failed.message);
		break;
	}
	case COM_EVT_COMMAND_STATUS: {
		cJSON_AddStringToObject(root, "evt", "command_status");
		cJSON_AddStringToObject(root, "correlation_id", evt->payload.command_status.correlation_id);
		const char *status_str = "unknown";
		com_cmd_status_t status = evt->payload.command_status.status;
		switch (status) {
			case CMD_STATUS_PENDING:   status_str = "pending";   break;
			case CMD_STATUS_DELIVERED: status_str = "delivered"; break;
			case CMD_STATUS_COMPLETED: status_str = "completed"; break;
			case CMD_STATUS_FAILED:    status_str = "failed";    break;
			case CMD_STATUS_TIMEOUT:   status_str = "timeout";   break;
		}
		cJSON_AddStringToObject(root, "status", status_str);
		if (evt->payload.command_status.reason[0] != '\0') {
			cJSON_AddStringToObject(root, "reason", evt->payload.command_status.reason);
		}
		if (evt->payload.command_status.ieee_addr != 0ULL) {
			char ieee_str[32];
			snprintf(ieee_str, sizeof(ieee_str), "0x%016llX",
				 (unsigned long long)evt->payload.command_status.ieee_addr);
			cJSON_AddStringToObject(root, "ieee_addr", ieee_str);
		}
		if (evt->payload.command_status.cluster_id != 0) {
			cJSON_AddNumberToObject(root, "cluster_id", evt->payload.command_status.cluster_id);
		}

		const char *corr_id = evt->payload.command_status.correlation_id;
		pending_ping_t *ping = find_pending_ping(corr_id);
		if (ping) {
			bool online = (status == CMD_STATUS_COMPLETED ||
				       status == CMD_STATUS_DELIVERED);
			if (online) {
				zb_device_mgr_touch_last_seen(ping->ieee);
			} else if (status == CMD_STATUS_TIMEOUT || status == CMD_STATUS_FAILED) {
				zb_device_mgr_set_online(ping->ieee, false);
			}
			emit_ping_result(ping->ieee, corr_id, online);
			clear_pending_ping(ping);
			/* Ping lifecycle is complete; do not also emit command_status. */
			suppress_json = true;
		}
		break;
	}
	default:
		cJSON_Delete(root);
		return;
	}

	if (!suppress_json) {
		send_json_line(root);
	}
	cJSON_Delete(root);
}

/* -------------------------------------------------------------------------- */
/* Tasks                                                                      */
/* -------------------------------------------------------------------------- */

/* RX: drain the driver ring buffer, assemble and parse lines. Never touches
 * the Zigbee stack, so the USB-CDC buffer always drains even while the worker
 * is blocked sending a command. */
static void rx_task(void *arg)
{
	(void)arg;
	uint8_t chunk[128];
	char line[SERIAL_LINE_MAX];
	size_t len = 0;
	bool overflow = false;

	while (1) {
		esp_task_wdt_reset();
		int n = usb_serial_jtag_read_bytes(chunk, sizeof(chunk),
						   pdMS_TO_TICKS(100));
		if (n < 0) {
			/* Driver not installed or in a bad state; avoid a tight loop. */
			vTaskDelay(pdMS_TO_TICKS(100));
			continue;
		}
		for (int i = 0; i < n; i++) {
			char c = (char)chunk[i];
			if (c == '\n') {
				if (overflow) {
					overflow = false;
					len = 0;
					hub_stats_inc(HUB_STATS_INVALID_JSON);
					send_simple_error("invalid_json");
					continue;
				}
				if (len > 0) {
					line[len] = '\0';
					handle_rx_line(line);
					len = 0;
				}
			} else if (c == '\r') {
				continue; /* host may send CRLF */
			} else if (len + 1 < sizeof(line)) {
				line[len++] = c;
			} else {
				overflow = true;
			}
		}
	}
}

static void cmd_worker_task(void *arg)
{
	(void)arg;
	serial_cmd_msg_t msg;

	while (1) {
		/* Watchdog kick every iteration: idle wakeups stay under the TWDT
		 * window, and a dispatch wedged inside a ZBOSS send path (>5 s, no
		 * kick) panics with a backtrace instead of the hub going mute
		 * until a manual reset. Dispatch is bounded to ~1.3 s otherwise
		 * (pace + Zigbee lock timeout + cJSON). */
		esp_task_wdt_reset();
		if (xQueueReceive(s_cmd_queue, &msg, pdMS_TO_TICKS(2000)) == pdTRUE) {
			dispatch_command(msg.root);
			cJSON_Delete(msg.root);
		}
	}
}

static void tx_task(void *arg)
{
	(void)arg;
	char *line = NULL;

	setvbuf(stdout, NULL, _IONBF, 0);

	while (1) {
		esp_task_wdt_reset();
		if (xQueueReceive(s_tx_queue, &line, pdMS_TO_TICKS(2000)) == pdTRUE) {
			if (s_stdout_mutex) {
				xSemaphoreTake(s_stdout_mutex, portMAX_DELAY);
			}
			/* Leading newline: ESP-IDF log output shares this console and a
			 * bootloader log tail may sit unprefixed in the CDC buffer; the
			 * extra frame keeps JSON lines parseable after such glue. */
			printf("\n%s\n", line);
			fflush(stdout);
			if (s_stdout_mutex) {
				xSemaphoreGive(s_stdout_mutex);
			}
			cJSON_free(line);
		}
	}
}

/* -------------------------------------------------------------------------- */
/* RX line ingestion                                                          */
/* -------------------------------------------------------------------------- */

static void handle_rx_line(char *line)
{
	cJSON *root = cJSON_Parse(line);
	if (!root) {
		ESP_LOGW(TAG, "Failed to parse JSON line: '%s'", line);
		hub_stats_inc(HUB_STATS_INVALID_JSON);
		send_simple_error("invalid_json");
		return;
	}

	cJSON *cmd = cJSON_GetObjectItem(root, "cmd");
	if (!cJSON_IsString(cmd)) {
		cJSON_Delete(root);
		send_simple_error("missing_cmd");
		return;
	}
	hub_stats_inc(HUB_STATS_CMDS_RECEIVED);

	serial_cmd_msg_t msg = { .root = root };
	if (xQueueSend(s_cmd_queue, &msg, 0) != pdTRUE) {
		ESP_LOGW(TAG, "Command queue full, dropping '%s'", cmd->valuestring);
		/* Negative ack so the host command does not hang until its TTL. */
		cJSON *err = cJSON_CreateObject();
		cJSON_AddStringToObject(err, "evt", "error");
		cJSON_AddStringToObject(err, "message", "busy");
		cJSON *corr = cJSON_GetObjectItem(root, "correlation_id");
		if (cJSON_IsString(corr)) {
			cJSON_AddStringToObject(err, "correlation_id", corr->valuestring);
		}
		send_json_line(err);
		cJSON_Delete(err);
		cJSON_Delete(root);
	}
}

/* -------------------------------------------------------------------------- */
/* Public API                                                                 */
/* -------------------------------------------------------------------------- */

esp_err_t serial_api_init(void)
{
	ESP_LOGI(TAG, "Starting USB Serial API tasks");

	s_stdout_mutex = xSemaphoreCreateMutex();
	if (s_stdout_mutex == NULL) {
		return ESP_ERR_NO_MEM;
	}
	memset(s_pending_pings, 0, sizeof(s_pending_pings));

	/*
	 * The console VFS stays in no-driver mode (direct FIFO writes), so this
	 * is the only driver install on the peripheral; the 2 KB RX ring buffer
	 * replaces the 256-byte console default that silently dropped bytes
	 * during command bursts.
	 */
	usb_serial_jtag_driver_config_t usj_cfg = {
		.rx_buffer_size = SERIAL_RX_RING_BYTES,
		.tx_buffer_size = SERIAL_TX_RING_BYTES,
	};
	esp_err_t err = usb_serial_jtag_driver_install(&usj_cfg);
	if (err != ESP_OK) {
		ESP_LOGE(TAG, "usb_serial_jtag driver install failed: %s",
			 esp_err_to_name(err));
		vSemaphoreDelete(s_stdout_mutex);
		s_stdout_mutex = NULL;
		return err;
	}

	s_cmd_queue = xQueueCreate(SERIAL_CMD_QUEUE_LEN, sizeof(serial_cmd_msg_t));
	s_tx_queue = xQueueCreate(SERIAL_TX_QUEUE_LEN, sizeof(char *));
	if (s_cmd_queue == NULL || s_tx_queue == NULL) {
		ESP_LOGE(TAG, "Failed to create serial queues");
		if (s_cmd_queue) vQueueDelete(s_cmd_queue);
		if (s_tx_queue) vQueueDelete(s_tx_queue);
		s_cmd_queue = NULL;
		s_tx_queue = NULL;
		vSemaphoreDelete(s_stdout_mutex);
		s_stdout_mutex = NULL;
		return ESP_ERR_NO_MEM;
	}

	com_pipeline_subscribe(serial_event_handler, NULL);

	BaseType_t ok = xTaskCreate(rx_task, "serial_rx", SERIAL_TASK_STACK, NULL, 6,
				    &s_rx_task_handle);
	if (ok == pdPASS) {
		ok = xTaskCreate(cmd_worker_task, "serial_cmd", SERIAL_TASK_STACK, NULL, 5,
				 &s_worker_task_handle);
	}
	if (ok == pdPASS) {
		ok = xTaskCreate(tx_task, "serial_tx", SERIAL_TASK_STACK, NULL, 5,
				 &s_tx_task_handle);
	}
	if (ok != pdPASS) {
		ESP_LOGE(TAG, "Failed to create serial tasks");
		return ESP_ERR_NO_MEM;
	}

	/* Subscribe the serial tasks to the task watchdog. The worker must kick
	 * per command; a wedge inside a ZBOSS send path then panics with a
	 * backtrace (and reboots, CONFIG_ESP_TASK_WDT_PANIC) instead of leaving
	 * the hub mute until a manual reset. */
	const TaskHandle_t wdt_tasks[] = {
		s_rx_task_handle, s_worker_task_handle, s_tx_task_handle,
	};
	for (size_t i = 0; i < sizeof(wdt_tasks) / sizeof(wdt_tasks[0]); i++) {
		esp_err_t wdt_err = esp_task_wdt_add(wdt_tasks[i]);
		if (wdt_err != ESP_OK) {
			ESP_LOGW(TAG, "TWDT subscribe failed for serial task %d: %s",
				 (int)i, esp_err_to_name(wdt_err));
		}
	}
	return ESP_OK;
}
