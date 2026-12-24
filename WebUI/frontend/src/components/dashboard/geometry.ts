/*
 * Pure resize math for the dashboard canvas: axis-aligned boxes in integer
 * grid units. No clamping happens here — the store's preview/commit path
 * clamps minimum sizes and x/y >= 0 (see useDashboard.previewPanelLayout).
 */

import type { Box } from '../../composables/useDashboard'

export type HandleId = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw'

/**
 * Apply a pointer delta (in grid units) to `orig` via the given handle.
 * Edge handles change one dimension, corner handles combine two:
 *   e: w+dx          w: x+dx, w-dx
 *   s: h+dy          n: y+dy, h-dy
 */
export function resizeByHandle(orig: Box, handle: HandleId, dxU: number, dyU: number): Box {
  let { x, y, w, h } = orig
  if (handle.includes('e')) w += dxU
  if (handle.includes('w')) {
    x += dxU
    w -= dxU
  }
  if (handle.includes('s')) h += dyU
  if (handle.includes('n')) {
    y += dyU
    h -= dyU
  }
  return { x, y, w, h }
}