import type { Box, Effect, Track } from '../api/types'
import { boxAt, HOLD_SECONDS, MAX_GAP_SECONDS } from './preview'
import { correctedFrom } from './timeline'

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
  { type: 'remove', label: 'Remove' },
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

/** `tracks` with one track per correction family (a track and the copies Move box made of it,
 * F-42, all called "face 1"): the newest that carries a mask, else the newest. Every other track
 * stays. The server picks a click or box among these too (`current_tracks` in
 * backend/src/vibe/api/targets.py), so the one outline shown is the one a click masks. */
export function currentTracks(tracks: Track[], masked: ReadonlySet<string>): Track[] {
  const family = new Map<string, Track[]>()
  for (const track of tracks) {
    const base = correctedFrom(track.track_id)
    family.set(base, [...(family.get(base) ?? []), track])
  }
  const keep = new Set<string>()
  for (const members of family.values()) {
    const carrying = members.filter((track) => masked.has(track.track_id))
    const pool = carrying.length > 0 ? carrying : members
    keep.add(pool[pool.length - 1].track_id)
  }
  return tracks.filter((track) => keep.has(track.track_id))
}

/** A frame this close to a keyframe is on it, as the server snaps a correction to its frame
 * (half a frame at 25 fps). */
const SAME_FRAME_S = 0.02

/** The detector gap `t` falls in, if it's longer than MAX_GAP_SECONDS: Move box can't correct a
 * box there (the server refuses it, `lost_gap_around` in backend/src/vibe/api/targets.py), so the
 * editor says so before the drag. Null anywhere else. */
export function lostGapAround(track: Track, t: number): [number, number] | null {
  const before = track.keyframes.filter((k) => k.t < t - SAME_FRAME_S)
  const after = track.keyframes.find((k) => k.t > t + SAME_FRAME_S)
  const last = before[before.length - 1]
  return last && after && after.t - last.t > MAX_GAP_SECONDS ? [last.t, after.t] : null
}
