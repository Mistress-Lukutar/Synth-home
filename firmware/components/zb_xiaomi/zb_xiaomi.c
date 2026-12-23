/*
 * File:   zb_xiaomi.c
 * Brief:  TLV decoder for the Xiaomi 0xFCC0 heartbeat payload.
 * Author: Mistress-Lukutar
 * Date:   2026-12-24
 * Version: v1.0.0
 */
#include <string.h>

#include "zb_xiaomi.h"
#include "com_pipeline.h"

#include "esp_log.h"

static const char *TAG = "zb_xiaomi";

/* Xiaomi private cluster: heartbeat attributes 0xFF01 (mainstream) and
 * 0x00F7 (newer E1/H1/H2 firmware). Payload is a flat TLV list:
 * {u8 element}{u8 zcl type}{value, little-endian}; fixed-width types carry
 * no length byte. The first content byte may be a container length byte on
 * some firmware generations, so the walk retries with offset 1. */
/* Heartbeat element ids mapped to state; everything else is ignored.
 * 3 device temperature (C), 5 power outage count, 149 energy, 150 voltage,
 * 151 current, 152 power. */
#define ZB_XM_ELEM_TEMPERATURE 3
#define ZB_XM_ELEM_OUTAGES     5
#define ZB_XM_ELEM_ENERGY      149
#define ZB_XM_ELEM_VOLTAGE     150
#define ZB_XM_ELEM_CURRENT     151
#define ZB_XM_ELEM_POWER       152

static uint8_t s_type_width(uint8_t type)
{
	if (type >= 0x20 && type <= 0x27) {
		return (uint8_t)(type - 0x1F); /* uint8..uint64 */
	}
	if (type >= 0x28 && type <= 0x2F) {
		return (uint8_t)(type - 0x27); /* int8..int64 */
	}
	if (type == 0x10) {
		return 1; /* bool */
	}
	if (type == 0x39 || type == 0x3A) {
		return 4; /* single (0x3A travels as a 4-byte float) */
	}
	return 0;
}

static void s_emit_element(uint64_t ieee, uint8_t endpoint, uint8_t id,
                           uint8_t type, const uint8_t *raw)
{
	if (id != ZB_XM_ELEM_TEMPERATURE && id != ZB_XM_ELEM_OUTAGES &&
	    id != ZB_XM_ELEM_ENERGY && id != ZB_XM_ELEM_VOLTAGE &&
	    id != ZB_XM_ELEM_CURRENT && id != ZB_XM_ELEM_POWER) {
		return;
	}

	com_state_change_t chg = {0};
	snprintf(chg.cluster, sizeof(chg.cluster), "0x%04X", ZB_XIAOMI_CLUSTER_ID);
	snprintf(chg.attribute, sizeof(chg.attribute), "0x%04X", id);
	chg.endpoint = endpoint;

	if (type == 0x10) {
		chg.type = 0;
		chg.value.b_val = raw[0] != 0;
	} else if (type == 0x39 || type == 0x3A) {
		float f;
		memcpy(&f, raw, sizeof(f));
		chg.type = 3;
		chg.value.f_val = f;
	} else {
		uint8_t width = s_type_width(type);
		uint64_t u = 0;
		for (uint8_t i = 0; i < width; i++) {
			u |= (uint64_t)raw[i] << (8 * i);
		}
		if (type >= 0x28) {
			chg.type = 1;
			chg.value.i_val = (int32_t)(int64_t)u;
		} else {
			/* Heartbeat magnitudes stay far below 2^32. */
			chg.type = 2;
			chg.value.u_val = (uint32_t)u;
		}
	}

	com_pipeline_emit_state_change(ieee, &chg);
}

/* Walk the TLV list from `offset`; return true when every element decoded
 * and at most two stray trailing bytes remain. `emit` publishes the mapped
 * elements instead of only validating. */
static bool s_walk(const uint8_t *buf, uint16_t size, uint16_t offset, bool emit,
                   uint64_t ieee, uint8_t endpoint)
{
	uint16_t pos = offset;
	while (pos + 1 < size) {
		uint8_t id = buf[pos];
		uint8_t type = buf[pos + 1];
		pos += 2;

		if (type == 0x41 || type == 0x42) { /* octet/char string */
			uint8_t len = buf[pos];
			if (pos + 1 + len > size) {
				return false;
			}
			pos += 1 + len;
			continue;
		}

		uint8_t width = s_type_width(type);
		if (width == 0 || pos + width > size) {
			return false;
		}
		if (emit) {
			s_emit_element(ieee, endpoint, id, type, &buf[pos]);
		}
		pos += width;
	}
	return (size - pos) <= 2;
}

void zb_xiaomi_handle_report(uint64_t ieee, uint8_t endpoint, uint16_t attr_id,
                             const uint8_t *payload, uint16_t size)
{
	if (payload == NULL || size == 0) {
		return;
	}
	if (attr_id != ZB_XIAOMI_ATTR_HEARTBEAT_1 &&
	    attr_id != ZB_XIAOMI_ATTR_HEARTBEAT_2) {
		return;
	}

	if (s_walk(payload, size, 0, false, ieee, endpoint)) {
		s_walk(payload, size, 0, true, ieee, endpoint);
		return;
	}
	if (s_walk(payload, size, 1, false, ieee, endpoint)) {
		s_walk(payload, size, 1, true, ieee, endpoint);
		return;
	}
	ESP_LOGW(TAG, "Unparsable heartbeat payload (attr 0x%04X, %u bytes)",
		 attr_id, size);
}