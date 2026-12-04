import type { Box } from '../api/types'

// Correcting a box by hand (F-42): the geometry BoxEditor uses, apart so it can be tested and so
// the component file only exports components.

export type Point = [number, number]

/** What a drag holds: the whole box, one corner, or nothing (a new box is drawn). */
export type Grip = 'move' | 'nw' | 'ne' | 'sw' | 'se' | 'draw'

/** The smallest a corrected box gets, a side as a fraction of the picture. The server takes
 * down to 0.5% (`MIN_BOX`); this keeps a box big enough to grab again. */
export const MIN_SIDE = 0.02

/** How far an arrow key moves or resizes the box. */
export const NUDGE = 0.01

const clamp = (v: number, low: number, high: number) => Math.min(high, Math.max(low, v))

/** `start` after a drag from `from` to `to` holding `grip`. Always inside the picture, and never
 * smaller than MIN_SIDE a side. */
export function moveBox(start: Box, grip: Grip, from: Point, to: Point): Box {
  const [x1, y1, x2, y2] = start
  const dx = to[0] - from[0]
  const dy = to[1] - from[1]
  switch (grip) {
    case 'move': {
      const mx = clamp(dx, -x1, 1 - x2)
      const my = clamp(dy, -y1, 1 - y2)
      return [x1 + mx, y1 + my, x2 + mx, y2 + my]
    }
    case 'draw': {
      const box: Box = [
        Math.min(from[0], to[0]),
        Math.min(from[1], to[1]),
        Math.max(from[0], to[0]),
        Math.max(from[1], to[1]),
      ]
      // A click, or a drag too small to be a box, leaves the box where it was.
      return box[2] - box[0] < MIN_SIDE || box[3] - box[1] < MIN_SIDE ? start : box
    }
    default: {
      const west = grip === 'nw' || grip === 'sw'
      const north = grip === 'nw' || grip === 'ne'
      return [
        west ? clamp(x1 + dx, 0, x2 - MIN_SIDE) : x1,
        north ? clamp(y1 + dy, 0, y2 - MIN_SIDE) : y1,
        west ? x2 : clamp(x2 + dx, x1 + MIN_SIDE, 1),
        north ? y2 : clamp(y2 + dy, y1 + MIN_SIDE, 1),
      ]
    }
  }
}

const ARROWS: Record<string, Point> = {
  ArrowLeft: [-NUDGE, 0],
  ArrowRight: [NUDGE, 0],
  ArrowUp: [0, -NUDGE],
  ArrowDown: [0, NUDGE],
}

/** `box` after an arrow key: moved, or with `resize` grown or shrunk from its bottom-right
 * corner. Null for any other key. */
export function nudgeBox(box: Box, key: string, resize: boolean): Box | null {
  const step = ARROWS[key]
  if (!step) return null
  return moveBox(box, resize ? 'se' : 'move', [0, 0], step)
}
