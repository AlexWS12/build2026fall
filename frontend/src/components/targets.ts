import type { Box, Effect, Track } from '../api/types'
import { boxAt, HOLD_SECONDS, MAX_GAP_SECONDS } from './preview'

// Click or draw a box to target (F-14): the helpers TargetLayer uses, apart so they can be tested
// and so the component file only exports components.

/** A drag shorter than this (a fraction of the picture) is a click, not a box. */
export const CLICK_SLOP = 0.01

export type EffectType = Effect['type']

/** The effects a hand edit offers, in the order the buttons show them. */
export const EFFECTS: { type: EffectType; label: string }[] = [
  { type: 'blur', label: 'Blur' },
  { type: 'pixelate', label: 'Pixelate' },
  { type: 'box', label: 'Black box' },
]

/** Whether the server counts `track` as on screen at `t`, so a click on its outline is never
 * answered "nothing is followed there". Like `TrackPath.at(t).lost` in render/geometry.py: a box
 * held more than HOLD_SECONDS from a keyframe is lost, past either end of the track and also in
 * the middle of a gap between keyframes longer than MAX_GAP_SECONDS. */
function seen(track: Track, t: number): boolean {
  const frames = track.keyframes
  const first = frames[0]
  const last = frames[frames.length - 1]
  if (t < first.t) return first.t - t <= HOLD_SECONDS
  if (t >= last.t) return t - last.t <= HOLD_SECONDS
  const next = frames.findIndex((k) => k.t > t)
  const a = frames[next - 1]
  const b = frames[next]
  if (b.t - a.t > MAX_GAP_SECONDS) return Math.min(t - a.t, b.t - t) <= HOLD_SECONDS
  return true
}

/** The targets the server follows that are on screen at `t`, with their box then. */
export function targetsAt(tracks: Track[], t: number): { track: Track; box: Box }[] {
  return tracks.filter((track) => seen(track, t)).map((track) => ({ track, box: boxAt(track, t) }))
}
