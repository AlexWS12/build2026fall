import type {
  BackgroundEffect,
  Box,
  Diarization,
  Effect,
  Rule,
  ShapeFrame,
  TimelineState,
  TimeRange,
  Track,
} from '../api/types'

// What the edits look and sound like at one moment, worked out in the browser so the player
// can preview them without a render. It follows the renderer's rules where they matter for
// safety (a masked target with no geometry covers the whole frame), but it is an approximation:
// the export is the exact result.

/** Keyframes further apart than this weren't seen in between: cover both ends and the gap
 * (render/geometry.py, MAX_GAP_SECONDS). */
export const MAX_GAP_SECONDS = 1

/** How long a box is held from a keyframe before the target counts as lost; also how long
 * before its first keyframe and after its last a standing rule masks a track
 * (render/geometry.py, HOLD_SECONDS). */
export const HOLD_SECONDS = 0.5

const inRange = (range: TimeRange, t: number) =>
  t >= range.start && (range.end === null || t < range.end)

const union = (a: Box, b: Box): Box => [
  Math.min(a[0], b[0]),
  Math.min(a[1], b[1]),
  Math.max(a[2], b[2]),
  Math.max(a[3], b[3]),
]

/** Where a track is at source time `t`. Past either end, its nearest box is held. */
export function boxAt(track: Track, t: number): Box {
  const frames = track.keyframes
  if (t <= frames[0].t) return frames[0].box
  const last = frames[frames.length - 1]
  if (t >= last.t) return last.box
  const next = frames.findIndex((k) => k.t > t)
  const a = frames[next - 1]
  const b = frames[next]
  if (b.t - a.t > MAX_GAP_SECONDS) return union(a.box, b.box)
  const f = (t - a.t) / (b.t - a.t)
  return a.box.map((v, i) => v + (b.box[i] - v) * f) as Box
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v))

function padded(box: Box, padding: number): Box {
  const px = (box[2] - box[0]) * padding
  const py = (box[3] - box[1]) * padding
  return [clamp01(box[0] - px), clamp01(box[1] - py), clamp01(box[2] + px), clamp01(box[3] + py)]
}

export interface PreviewMask {
  trackId: string
  /** Null: the track has no geometry, so the whole frame is covered (fail closed). */
  box: Box | null
  effect: Effect
  /** Set when a standing rule (F-51) made this mask, rather than an explicit one. */
  ruleId?: string
}

/** Every mask in effect at source time `t`: explicit masks by track id, then standing rules by
 * rule id, as render/frame.py draws them. `analysed`: whether `tracks` come from an analysis. */
export function masksAt(
  state: TimelineState,
  tracks: Track[],
  t: number,
  analysed: boolean,
): PreviewMask[] {
  const byId = new Map(tracks.map((track) => [track.track_id, track]))
  const masks: PreviewMask[] = []
  const byTrack = Object.entries(state.masks).sort(([a], [b]) => (a < b ? -1 : 1))
  for (const [trackId, spans] of byTrack) {
    const span = spans.find((s) => inRange(s, t))
    if (!span) continue
    const track = byId.get(trackId)
    masks.push({
      trackId,
      effect: span.effect,
      box: track ? padded(boxAt(track, t), span.effect.padding) : null,
    })
  }
  const rules = state.rules
    .filter((rule) => rule.time_range === null || inRange(rule.time_range, t))
    .sort((a, b) => (a.rule_id < b.rule_id ? -1 : 1))
  for (const rule of rules) masks.push(...ruleMasks(rule, tracks, t, analysed))
  return masks
}

/** What one standing rule masks at `t`. Unknown identities are masked; and with no analysis,
 * or no detector track with the rule's label, the whole frame is (the export refuses those). */
function ruleMasks(rule: Rule, tracks: Track[], t: number, analysed: boolean): PreviewMask[] {
  const { rule_id: ruleId, effect } = rule
  const detected = tracks.some(
    (track) => track.source === 'detector' && track.label === rule.category,
  )
  if (!analysed || !detected) return [{ trackId: ruleId, ruleId, effect, box: null }]
  const masks: PreviewMask[] = []
  for (const track of tracks) {
    if (track.label !== rule.category) continue
    const excepted = track.identity != null && rule.except_identities.includes(track.identity)
    const lo = track.keyframes[0].t - HOLD_SECONDS
    const hi = track.keyframes[track.keyframes.length - 1].t + HOLD_SECONDS
    if (excepted || t < lo || t > hi) continue
    // Before lo the box is held from lo, as the renderer does.
    const box = padded(boxAt(track, Math.max(t, lo)), effect.padding)
    masks.push({ trackId: track.track_id, ruleId, effect, box })
  }
  return masks.sort((a, b) => (a.trackId < b.trackId ? -1 : 1))
}

/** How much a kept person's box grows in a background edit (render/background.py,
 * KEEP_PADDING). */
export const KEEP_PADDING = 0.15

export interface PreviewBackground {
  effect: BackgroundEffect
  /** The people kept as they are: padded boxes. Empty: the whole frame changes. */
  keep: Box[]
}

/**
 * The background edit at source time `t` (F-63), as render/frame.py draws it: everything except
 * the tracks labelled like its `keep`, each kept by its padded box over a standing rule's window.
 * The export keeps a person by their shape when a segmenter is set; the preview always keeps the
 * box. With no analysis, or no detector track with that label, nobody is kept (the export
 * refuses those, as the toolbox does before writing one). Null: no background edit now.
 */
export function backgroundAt(
  state: TimelineState,
  tracks: Track[],
  t: number,
  analysed: boolean,
): PreviewBackground | null {
  const span = (state.background ?? []).find((s) => inRange(s, t))
  if (!span) return null
  const detected = tracks.some((track) => track.source === 'detector' && track.label === span.keep)
  if (!analysed || !detected) return { effect: span.effect, keep: [] }
  const keep: Box[] = []
  for (const track of tracks) {
    if (track.label !== span.keep) continue
    const lo = track.keyframes[0].t - HOLD_SECONDS
    const hi = track.keyframes[track.keyframes.length - 1].t + HOLD_SECONDS
    if (t < lo || t > hi) continue
    keep.push(padded(boxAt(track, Math.max(t, lo)), KEEP_PADDING))
  }
  return { effect: span.effect, keep }
}

/** A shape this close in time to a keyframe's is still drawn; further, the box is. */
const SHAPE_SECONDS = 0.5

/**
 * The shape to clip a mask to at source time `t` (F-15): the one made at the nearest keyframe,
 * if it is close enough. None means the box, as before.
 */
export function shapeAt(frames: ShapeFrame[] | undefined, t: number): ShapeFrame | null {
  let best: ShapeFrame | null = null
  for (const frame of frames ?? []) {
    const gap = Math.abs(frame.t - t)
    if (gap <= SHAPE_SECONDS && (!best || gap < Math.abs(best.t - t))) best = frame
  }
  return best
}

/** The cut that removes source time `t`, if any. */
export const cutAt = (state: TimelineState, t: number): TimeRange | null =>
  state.cuts.find((cut) => inRange(cut, t)) ?? null

/**
 * True when the sound is muted at source time `t`: by an all-audio mute, or by a speaker mute
 * (F-32) while that speaker talks, as the renderer resolves it (render/audio.py). The voices
 * can't be pulled apart, so whoever talks over a muted speaker goes quiet too, as in the
 * export. Without `speakers` a speaker mute plays unmuted here; the export refuses it.
 */
export const mutedAt = (
  state: TimelineState,
  t: number,
  speakers: Diarization | null = null,
): boolean =>
  state.mutes.some(
    (mute) =>
      inRange(mute, t) &&
      (mute.speaker === null ||
        (speakers?.turns.some(
          (turn) => turn.speaker === mute.speaker && t >= turn.start && t < turn.end,
        ) ??
          false)),
  )

/** The speaker who talks most during `[start, end)`, e.g. "S2", or null when nobody does. */
export function speakerOf(
  speakers: Diarization | null,
  start: number,
  end: number,
): string | null {
  if (!speakers) return null
  const talk = new Map<string, number>()
  for (const turn of speakers.turns) {
    const overlap = Math.min(turn.end, end) - Math.max(turn.start, start)
    if (overlap > 0) talk.set(turn.speaker, (talk.get(turn.speaker) ?? 0) + overlap)
  }
  let best: string | null = null
  for (const [speaker, seconds] of talk) {
    if (best === null || seconds > (talk.get(best) ?? 0)) best = speaker
  }
  return best
}

/** How long the export will be: the source without its cuts. Cuts in the state never overlap. */
export function outputDuration(state: TimelineState, duration: number): number {
  const removed = state.cuts.reduce(
    (sum, cut) => sum + Math.max(0, Math.min(cut.end ?? duration, duration) - cut.start),
    0,
  )
  return Math.max(0, duration - removed)
}
