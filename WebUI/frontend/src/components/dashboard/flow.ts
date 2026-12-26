/*
 * Pure ordering math for the compact view: widgets leave their absolute
 * boxes and wrap in lines (PanelCard's flow mode). Rows are inferred from
 * the authored layout, so the result depends only on the widget boxes.
 * Nothing here touches the DOM or the store.
 */

import type { Box } from '../../composables/useDashboard'

/** Reading order plus the ids of the widgets that open a new row. */
export interface FlowOrder<T> {
  nodes: T[]
  /** First widget of every row after the first; the first needs no break. */
  rowStarts: Set<string>
}

/**
 * Order `items` by their boxes, top-to-bottom then left-to-right, and flag
 * the ones that open a row. An item opens a row when its top edge is at or
 * below the bottom of the row being built; items stacked beside a taller
 * one stay in that row. Ties keep the given order.
 */
export function orderForFlow<T extends { id: string }>(
  items: T[],
  boxOf: (item: T) => Box,
): FlowOrder<T> {
  const ordered = items
    .map((item, index) => ({ item, index, box: boxOf(item) }))
    .sort((a, b) => a.box.y - b.box.y || a.box.x - b.box.x || a.index - b.index)
  const rowStarts = new Set<string>()
  let rowBottom = -Infinity
  for (const { item, box } of ordered) {
    if (box.y >= rowBottom) {
      // The leading widget opens the body, so it needs no break element.
      if (rowBottom !== -Infinity) rowStarts.add(item.id)
      rowBottom = box.y + box.h
    } else {
      rowBottom = Math.max(rowBottom, box.y + box.h)
    }
  }
  return { nodes: ordered.map((e) => e.item), rowStarts }
}
