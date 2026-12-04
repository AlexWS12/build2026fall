import type { TimelineState, TimeRange, Track } from '../api/types'

export interface LaneSpan extends TimeRange {
  label: string
  /** The request that made it, when the state says (cuts don't). */
  requestId: string | null
}

export interface Lane {
  /** Stable id: the track id for a mask lane, the lane name otherwise. */
  id: string
  name: string
  kind: 'mask' | 'cut' | 'mute' | 'filter' | 'look' | 'background'
  spans: LaneSpan[]
}

/** "face 1", "face 2", "person 1"... for tracks the analysis knows; the id for the rest. */
export function trackNames(tracks: Track[]): Map<string, string> {
  const counts = new Map<string, number>()
  const names = new Map<string, string>()
  const ids = new Set(tracks.map((track) => track.track_id))
  for (const track of tracks) {
    // A box corrected by hand (F-42) is a copy of its track: it keeps that track's name.
    const base = correctedFrom(track.track_id)
    if (base !== track.track_id && ids.has(base)) continue
    const n = (counts.get(track.label) ?? 0) + 1
    counts.set(track.label, n)
    names.set(track.track_id, `${track.label.replaceAll('_', ' ')} ${n}`)
  }
  for (const track of tracks) {
    const base = names.get(correctedFrom(track.track_id))
    if (!names.has(track.track_id) && base) names.set(track.track_id, base)
  }
  return names
}

/** What the server adds to a track's id for a copy with a box corrected by hand (F-42),
 * `CORRECTED` in backend/src/vibe/api/targets.py: `trk_1` corrected is `trk_1.fix_<hex>`. */
export const CORRECTED = '.fix_'

/** The track a corrected copy was made from; the id itself for any other track. */
export function correctedFrom(trackId: string): string {
  const at = trackId.indexOf(CORRECTED)
  return at > 0 ? trackId.slice(0, at) : trackId
}

/**
 * One lane per masked track, then cuts, mutes, audio filters, background edits (F-63) and
 * generated looks (F-65), in that fixed order. Only lanes
 * with at least one edit are returned: the timeline starts empty and a lane appears with the
 * first edit of its kind (and goes away when undo removes the last one).
 */
export function lanesOf(state: TimelineState, tracks: Track[] = []): Lane[] {
  const names = trackNames(tracks)
  const masks: Lane[] = Object.entries(state.masks).map(([trackId, spans]) => ({
    id: trackId,
    name: names.get(trackId) ?? trackId,
    kind: 'mask',
    spans: spans.map((s) => ({
      ...s,
      label: `${s.effect.type} (${s.op_id}, ${s.request_id})`,
      requestId: s.request_id,
    })),
  }))
  const fixed: Lane[] = [
    {
      id: 'Cuts',
      name: 'Cut',
      kind: 'cut',
      spans: state.cuts.map((c) => ({ ...c, label: 'cut', requestId: null })),
    },
    {
      id: 'Mutes',
      name: 'Mute',
      kind: 'mute',
      spans: state.mutes.map((s) => ({
        ...s,
        label: `mute ${s.speaker ?? 'all audio'} (${s.op_id}, ${s.request_id})`,
        requestId: s.request_id,
      })),
    },
    {
      id: 'Audio filters',
      name: 'Filter',
      kind: 'filter',
      spans: state.audio_filters.map((s) => ({
        ...s,
        label: `${s.filter} (${s.op_id}, ${s.request_id})`,
        requestId: s.request_id,
      })),
    },
    {
      id: 'Background',
      name: 'Background',
      kind: 'background',
      spans: (state.background ?? []).map((s) => ({
        ...s,
        label:
          `background ${s.effect.type === 'blur' ? 'blurred' : s.effect.color}, ` +
          `the people kept (${s.op_id}, ${s.request_id})`,
        requestId: s.request_id,
      })),
    },
    {
      id: 'Looks',
      name: 'Look',
      kind: 'look',
      spans: (state.looks ?? []).map((s) => ({
        ...s,
        label: `look "${s.description}", in the export only (${s.op_id}, ${s.request_id})`,
        requestId: s.request_id,
      })),
    },
  ]
  return [...masks.filter((lane) => lane.spans.length > 0), ...fixed.filter((lane) => lane.spans.length > 0)]
}

/** Without the video's duration, fit the latest time the state mentions, plus some room. */
export function fallbackDuration(state: TimelineState): number {
  const ranges = [
    ...Object.values(state.masks).flat(),
    ...state.cuts,
    ...state.mutes,
    ...state.audio_filters,
    ...(state.looks ?? []),
    ...(state.background ?? []),
  ]
  const latest = Math.max(0, ...ranges.map((r) => r.end ?? r.start))
  return Math.max(10, Math.ceil(latest * 1.1))
}

/** Whole seconds as M:SS, for clocks and lengths: 8.7 -> "0:08". */
export const formatTime = (seconds: number) =>
  `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`

/*
 * On-screen time is the time in the edited video: the source with its cuts taken out. Chat
 * requests read times that way (agent/execute.py, ScreenTime), so every time the UI shows next to
 * the edit is on-screen too (bug 3). The lanes are still drawn on the source, where every edit is.
 * These mirror TimelineState.source_to_output / output_to_source (contract/state.py).
 */

const sortedCuts = (state: TimelineState) => [...state.cuts].sort((a, b) => a.start - b.start)

/** Where source time `t` shows on screen. Inside a cut, at the cut point. */
export function toScreen(state: TimelineState, t: number): number {
  let removed = 0
  for (const cut of sortedCuts(state)) {
    if (cut.start >= t) break
    removed += Math.min(cut.end ?? t, t) - cut.start
  }
  return t - removed
}

/** The source time shown at on-screen time `t`; at a cut point, the frame after the cut. Past
 * the end of what's left, the start of the last cut that runs to the end. */
export function fromScreen(state: TimelineState, t: number): number {
  let source = Math.max(0, t)
  for (const cut of sortedCuts(state)) {
    if (cut.start > source) break
    if (cut.end === null) return cut.start
    source += cut.end - cut.start
  }
  return source
}

/**
 * Where an edit starts or ends, as M:SS with tenths when there are some: 2 -> "0:02",
 * 1.8 -> "0:01.8". The same as the chat's replies, so a trim, a review item or a span's
 * tooltip never reads a different time from the chat line about it (bug D).
 */
export function formatAt(seconds: number): string {
  const tenths = Math.round(seconds * 10)
  const whole = Math.floor(tenths / 10)
  const text = `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
  return tenths % 10 ? `${text}.${tenths % 10}` : text
}

/**
 * The part of the source that cuts at its two ends leave: what trimming has kept so far. Cuts in
 * the middle don't count. Times are source seconds; a video cut entirely keeps nothing to show,
 * so the whole length comes back then.
 */
export function keptRange(state: TimelineState, total: number): [number, number] {
  const touching = 0.05
  const cuts = [...state.cuts].sort((a, b) => a.start - b.start)
  let start = 0
  for (const cut of cuts) {
    if (cut.start <= start + touching) start = Math.max(start, cut.end ?? total)
  }
  let end = total
  for (const cut of [...cuts].reverse()) {
    if ((cut.end ?? total) >= end - touching) end = Math.min(end, cut.start)
  }
  return start < end ? [Math.max(0, start), Math.min(total, end)] : [0, total]
}

/** The renderer names a track by its id ("trk_9902_5: lost…"); show the timeline's name instead. */
export function namedIssue(issue: string, names: Map<string, string>): string {
  const colon = issue.indexOf(': ')
  const name = colon > 0 ? names.get(issue.slice(0, colon)) : undefined
  return name ? `${name}${issue.slice(colon)}` : issue
}
