/**
 * Shared graph color theme — the single source of truth for node colors.
 *
 * Node color reflects its category (group); port/edge color reflects the data
 * type and is unique per type (int != float). Consumed by NodeCanvas and
 * NodePalette so the palette dots and the canvas never drift apart.
 */

/** Category -> node header/underline/palette-dot color. */
export const CATEGORY_COLORS: Record<string, string> = {
  primitive: '#ffaa00',
  device: '#00ff88',
  group: '#00ffcc',
  color: '#ff55ff',
  panel: '#00ccff',
  flow: '#aa88ff',
  math: '#ff77aa',
  custom: '#ffdd55',
  network: '#5588ff',
  logic: '#ff8844',
}

/** Data type -> port ring / edge color. Each type is unique. */
export const PORT_TYPE_COLORS: Record<string, string> = {
  bool: '#ff5555',
  int: '#55aaff',
  float: '#00ffff',
  string: '#ffaa55',
  device: '#00ff88',
  color: '#ff55ff',
  trigger: '#ffff55',
}

const FALLBACK_COLOR = '#888'

/** Color for a node category (falls back to neutral grey). */
export function categoryColor(category: string): string {
  return CATEGORY_COLORS[category] || FALLBACK_COLOR
}

/** Color for a data type (falls back to neutral grey). */
export function portColor(type: string): string {
  return PORT_TYPE_COLORS[type] || FALLBACK_COLOR
}

/**
 * Effective data type of a port. The `math` node's ports (a/b/result) follow
 * its `type` config (int/float) instead of the static registry declaration, so
 * inputs and the result stay in one numeric type. `logic_switch` does the same
 * with bool/int/float/string operands.
 */
export function effectivePortType(
  nodeType: string,
  nodeData: Record<string, unknown> | undefined,
  portName: string,
  declared: string,
): string {
  if (
    nodeType === 'math' &&
    (portName === 'a' || portName === 'b' || portName === 'result')
  ) {
    return nodeData?.type === 'int' ? 'int' : 'float'
  }
  if (
    nodeType === 'logic_switch' &&
    (portName === 'a' || portName === 'b' || portName === 'result')
  ) {
    const t = nodeData?.type
    return t === 'bool' || t === 'int' || t === 'float' || t === 'string' || t === 'color'
      ? t
      : 'float'
  }
  return declared
}