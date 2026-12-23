/*
 * File:   zb_xiaomi.h
 * Brief:  Decoder for Xiaomi/Lumi private cluster 0xFCC0 heartbeat reports.
 * Author: Mistress-Lukutar
 * Date:   2026-12-24
 * Version: v1.0.0
 */
#ifndef ZB_XIAOMI_H
#define ZB_XIAOMI_H

#include <stdint.h>

/* Heartbeat attribute ids: 0xFF01 mainstream, 0x00F7 newer E1/H1/H2 fw. */
#define ZB_XIAOMI_CLUSTER_ID       0xFCC0
#define ZB_XIAOMI_ATTR_HEARTBEAT_1 0xFF01
#define ZB_XIAOMI_ATTR_HEARTBEAT_2 0x00F7

/*
 * Handle one attribute report on the Xiaomi private cluster (0xFCC0).
 * Heartbeat attributes (0xFF01 / 0x00F7) carry a flat TLV payload; the
 * decoded fields are emitted as state changes on cluster 0xFCC0 with the
 * element id as attribute id. Plain attributes of the cluster are emitted
 * by the caller.
 */
void zb_xiaomi_handle_report(uint64_t ieee, uint8_t endpoint, uint16_t attr_id,
                             const uint8_t *payload, uint16_t size);

#endif /* ZB_XIAOMI_H */