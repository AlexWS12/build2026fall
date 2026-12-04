import { useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react'
import type { Box } from '../api/types'
import { moveBox, nudgeBox, type Grip, type Point } from './boxEdit'
import styles from './BoxEditor.module.css'

const clamp01 = (v: number) => Math.min(1, Math.max(0, v))

const CORNERS: Exclude<Grip, 'move' | 'draw'>[] = ['nw', 'ne', 'sw', 'se']

/**
 * Correct a mask's box by hand (F-42): drag the box onto the target, drag a corner to resize it,
 * or drag anywhere else to draw it again. Arrow keys move it (with Shift, they resize it).
 * Covers the picture while open, so nothing under it takes the clicks. Boxes are normalized
 * (0..1), like the contract's.
 */
export function BoxEditor({
  box,
  label,
  onChange,
}: {
  box: Box
  /** The target's name, for the screen reader and the tag on the box. */
  label: string
  onChange: (box: Box) => void
}) {
  const [drag, setDrag] = useState<{ grip: Grip; from: Point; start: Box } | null>(null)

  function at(event: PointerEvent<HTMLDivElement>): Point {
    const rect = event.currentTarget.getBoundingClientRect()
    return [
      clamp01((event.clientX - rect.left) / (rect.width || 1)),
      clamp01((event.clientY - rect.top) / (rect.height || 1)),
    ]
  }

  function down(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    event.currentTarget.setPointerCapture?.(event.pointerId)
    const target = event.target as HTMLElement
    const grip = (target.closest('[data-grip]')?.getAttribute('data-grip') as Grip | null) ?? 'draw'
    setDrag({ grip, from: at(event), start: box })
  }

  function move(event: PointerEvent<HTMLDivElement>) {
    if (!drag) return
    onChange(moveBox(drag.start, drag.grip, drag.from, at(event)))
  }

  function key(event: KeyboardEvent<HTMLElement>) {
    const next = nudgeBox(box, event.key, event.shiftKey)
    if (!next) return
    event.preventDefault()
    onChange(next)
  }

  return (
    <div
      className={styles.layer}
      role="application"
      aria-label={`Drag the box onto ${label}, drag a corner to resize it, or draw a new one`}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={() => setDrag(null)}
      onPointerCancel={() => setDrag(null)}
    >
      <div
        className={styles.box}
        style={place(box)}
        data-grip="move"
        data-testid="box-editor"
        tabIndex={0}
        role="slider"
        aria-label={`Box on ${label}: arrow keys move it, Shift with arrows resizes it`}
        aria-valuetext={box.map((v) => v.toFixed(2)).join(', ')}
        onKeyDown={key}
      >
        <span className={styles.name}>{label}</span>
        {CORNERS.map((corner) => (
          <span
            key={corner}
            className={`${styles.grip} ${styles[corner]}`}
            data-grip={corner}
            data-testid={`grip-${corner}`}
          />
        ))}
      </div>
    </div>
  )
}

function place([x1, y1, x2, y2]: Box): CSSProperties {
  return {
    left: `${x1 * 100}%`,
    top: `${y1 * 100}%`,
    width: `${(x2 - x1) * 100}%`,
    height: `${(y2 - y1) * 100}%`,
  }
}
