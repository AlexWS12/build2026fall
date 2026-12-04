import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { Rule, TimelineState, Track } from '../api/types'
import { Panel } from './Panel'
import { outputDuration } from './preview'
import { fallbackDuration, formatAt, formatTime, fromScreen, keptRange, lanesOf, toScreen, type Lane } from './timeline'
import styles from './TimelineView.module.css'

/** One clip in the Clips lane: where it plays now and what it's called (F-62). */
export interface ClipLaneItem {
  clip_id: string
  name: string
  start: number
  end: number
}

/** The trim handles move in tenths of a second, and never closer than that to each other. */
const TRIM_STEP = 0.1
/** Arrow keys move the playhead by this much; Page Up / Down by five times as much. */
const SEEK_STEP = 1
/** More mask targets than this fold into one "All targets" lane until the viewer opens them. */
const FOLD_AT = 4

export function TimelineView({
  state,
  duration,
  tracks,
  time,
  focusedRequest,
  className,
  onSeek,
  onFocusRequest,
  onHoverTrack,
  onTrim,
  trimDisabled = false,
  clips,
  onReorderClips,
  onRemoveClip,
  onAddClip,
}: {
  state: TimelineState | null
  /** Seconds of source video. Null until it's known. */
  duration: number | null
  /** Analysis tracks, to name mask lanes by what they are. */
  tracks?: Track[]
  /** The player's position in source seconds, drawn as the playhead. */
  time?: number
  /** Spans this request made stand out; the rest dim. */
  focusedRequest?: string | null
  className?: string
  onSeek?: (seconds: number) => void
  onFocusRequest?: (requestId: string | null) => void
  /** A mask lane's target while the pointer is on its lane (to outline it in the player). */
  onHoverTrack?: (trackId: string | null) => void
  /** Keep only `start`..`end` of the source (the trim handles). No handles without it. */
  onTrim?: (start: number, end: number) => void
  /** True while the project is busy: the handles stay put and Trim waits. */
  trimDisabled?: boolean
  /** A multi-clip project's clips in their current order (F-62): drawn as a Clips lane. */
  clips?: ClipLaneItem[]
  /** Put the clips in this order (clip ids); edits move with their clips. No move buttons
   * without it. */
  onReorderClips?: (order: string[]) => void
  /** Take a clip out (undo brings it back). No remove buttons without it. */
  onRemoveClip?: (clipId: string) => void
  /** Add a clip at the end. No Add button without it. */
  onAddClip?: (file: File) => void
}) {
  const [handles, setHandles] = useState<{ key: string; start: number; end: number } | null>(null)
  /** Whether the mask lanes are shown one per target; null until the viewer picks. */
  const [fold, setFold] = useState<boolean | null>(null)
  /** The track area (lanes without their names): where a time is drawn, so where to read one. */
  const rail = useRef<HTMLSpanElement>(null)
  const scrubbing = useRef(false)

  if (!state) {
    return (
      <Panel title="Timeline" className={className}>
        <p className={styles.empty}>No edits yet.</p>
      </Panel>
    )
  }

  const total = duration ?? fallbackDuration(state)
  const percent = (t: number) => `${Math.min(100, (t / total) * 100)}%`
  const output = outputDuration(state, total)
  // Times read on screen, as chat requests do (bug 3); the lanes are still drawn on the source.
  // A tick sits where its on-screen time is shown, so after a cut the labels stay round and
  // the ticks bunch up around the cut.
  const cut = state.cuts.length > 0
  const screen = (t: number) => toScreen(state, t)
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) =>
    cut ? { at: fromScreen(state, f * output), label: f * output } : { at: f * total, label: f * total },
  )
  const range = (start: number, end: number | null) =>
    `${formatAt(screen(start))}–${end === null ? 'end' : formatAt(screen(end))}`

  const lanes = lanesOf(state, tracks)
  const maskLanes = lanes.filter((lane) => lane.kind === 'mask')
  const otherLanes = lanes.filter((lane) => lane.kind !== 'mask')
  // Many targets fold into one lane; a few show one lane each. The viewer's choice wins.
  const masksOpen = fold ?? maskLanes.length <= FOLD_AT

  function renderLane(lane: Lane) {
    const grouped = lane.kind === 'mask'
    return (
      <li
        key={lane.id}
        className={`${styles.lane}${grouped ? ` ${styles.inGroup}` : ''}`}
        onMouseEnter={() => onHoverTrack?.(grouped && lane.id !== 'All targets' ? lane.id : null)}
        onMouseLeave={() => onHoverTrack?.(null)}
      >
        <span className={styles.laneName} title={lane.id}>
          {grouped ? lane.name : <span className={`${styles.tag} ${styles[lane.kind]}`}>{lane.name}</span>}
        </span>
        <span className={styles.track}>
          {lane.spans.map((span, i) => {
            const end = span.end ?? total
            const dimmed =
              !!focusedRequest && span.requestId !== null && span.requestId !== focusedRequest
            return (
              <span
                // One op on several targets repeats start and label in "All targets" (dry run 5).
                key={`${i}-${span.start}-${span.label}`}
                className={`${styles.span} ${styles[lane.kind]}${dimmed ? ` ${styles.dimmed}` : ''}`}
                style={{ left: percent(span.start), width: percent(end - span.start) }}
                title={
                  lane.kind === 'cut'
                    ? `cut at ${formatAt(screen(span.start))} (source ${formatAt(span.start)}–${
                        span.end === null ? 'end' : formatAt(span.end)
                      })`
                    : `${span.label}: ${range(span.start, span.end)}`
                }
                onMouseEnter={() => span.requestId && onFocusRequest?.(span.requestId)}
                onMouseLeave={() => span.requestId && onFocusRequest?.(null)}
              />
            )
          })}
        </span>
      </li>
    )
  }

  // What earlier trims (cuts at either end) left: the handles start there and can't leave it,
  // since only undo brings cut footage back. Handles moved for another video or before another
  // edit changed that range start over.
  const [keptStart, keptEnd] = keptRange(state, total)
  const key = `${total}|${keptStart}|${keptEnd}`
  const trim = handles && handles.key === key ? handles : { key, start: keptStart, end: keptEnd }
  const pending = trim.start > keptStart || trim.end < keptEnd
  const alreadyTrimmed = keptStart > 0 || keptEnd < total
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
  const setTrim = (start: number, end: number) => setHandles({ key, start, end })

  const seekAt = (clientX: number) => {
    const box = rail.current?.getBoundingClientRect()
    if (!onSeek || !box || box.width <= 0) return
    onSeek(clamp((clientX - box.left) / box.width, 0, 1) * total)
  }

  // The playhead follows the pointer from the moment it goes down on the ruler or the lanes until
  // it's let go, even outside the timeline (pointer capture).
  const scrub = {
    onPointerDown(event: PointerEvent<HTMLElement>) {
      if (!onSeek || event.button !== 0) return
      scrubbing.current = true
      event.currentTarget.setPointerCapture?.(event.pointerId)
      seekAt(event.clientX)
    },
    onPointerMove(event: PointerEvent<HTMLElement>) {
      if (scrubbing.current) seekAt(event.clientX)
    },
    onPointerUp() {
      scrubbing.current = false
    },
    onPointerCancel() {
      scrubbing.current = false
    },
  }

  function seekByKey(event: KeyboardEvent<HTMLElement>) {
    if (!onSeek) return
    const now = time ?? 0
    const to: Record<string, number> = {
      ArrowLeft: now - SEEK_STEP,
      ArrowRight: now + SEEK_STEP,
      PageDown: now - 5 * SEEK_STEP,
      PageUp: now + 5 * SEEK_STEP,
      Home: 0,
      End: total,
    }
    if (!(event.key in to)) return
    event.preventDefault()
    onSeek(clamp(to[event.key], 0, total))
  }

  return (
    <Panel title="Timeline" className={className}>
      <div className={styles.timeline}>
        {state.cuts.length > 0 && duration !== null && (
          <p className={styles.summary}>
            {formatAt(total)} of source, {formatAt(output)} after cuts. Times are after cuts,
            as chat reads them.
          </p>
        )}
        <div className={`${styles.axis}${onSeek ? ` ${styles.scrub}` : ''}`} aria-hidden="true" {...scrub}>
          {ticks.map((t, i) => (
            <span key={i} style={{ left: percent(t.at) }}>
              {formatTime(t.label)}
            </span>
          ))}
        </div>
        {onTrim && duration !== null && (
          <div className={`${styles.lane} ${styles.trimLane}`}>
            <span className={styles.laneName}>Trim</span>
            <span className={styles.trimTrack}>
              {/* Already trimmed away (undo brings it back), then about to be. */}
              <span className={styles.trimGone} style={{ left: 0, width: percent(keptStart) }} />
              <span
                className={styles.trimGone}
                style={{ left: percent(keptEnd), width: percent(total - keptEnd) }}
              />
              <span
                className={styles.trimShade}
                style={{ left: percent(keptStart), width: percent(trim.start - keptStart) }}
              />
              <span
                className={styles.trimShade}
                style={{ left: percent(trim.end), width: percent(keptEnd - trim.end) }}
              />
              <span
                className={styles.trimKept}
                style={{ left: percent(trim.start), width: percent(trim.end - trim.start) }}
              />
              <input
                type="range"
                aria-label="Trim start"
                className={styles.trimHandle}
                min={0}
                max={total}
                step={TRIM_STEP}
                value={trim.start}
                disabled={trimDisabled}
                onChange={(e) =>
                  setTrim(clamp(Number(e.target.value), keptStart, trim.end - TRIM_STEP), trim.end)
                }
              />
              <input
                type="range"
                aria-label="Trim end"
                className={styles.trimHandle}
                min={0}
                max={total}
                step={TRIM_STEP}
                value={trim.end}
                disabled={trimDisabled}
                onChange={(e) =>
                  setTrim(trim.start, clamp(Number(e.target.value), trim.start + TRIM_STEP, keptEnd))
                }
              />
            </span>
            <span className={styles.trimActions}>
              {alreadyTrimmed && !pending && (
                <span className={styles.trimNote}>
                  Kept source {formatAt(keptStart)}–{formatAt(keptEnd)}. Undo brings the rest back.
                </span>
              )}
              <button
                type="button"
                className={styles.trimButton}
                disabled={trimDisabled || !pending}
                onClick={() => {
                  onTrim(trim.start, trim.end)
                  setHandles(null)
                }}
              >
                {/* On screen, as the ruler and chat read times (dry run 4, bug 3). */}
                {pending ? `Trim to ${range(trim.start, trim.end)}` : 'Drag to trim'}
              </button>
              {pending && (
                <button type="button" className={styles.trimReset} onClick={() => setHandles(null)}>
                  Reset
                </button>
              )}
            </span>
          </div>
        )}
        {clips && clips.length > 0 && (
          <div className={`${styles.lane} ${styles.clipLane}`}>
            <span className={styles.laneName}>
              Clips
              {onAddClip && (
                <label className={styles.clipAdd} aria-disabled={trimDisabled}>
                  +<span className={styles.visuallyHidden}>Add a clip</span>
                  <input
                    type="file"
                    accept="video/*,image/jpeg,image/png,image/webp"
                    aria-label="Add a clip"
                    disabled={trimDisabled}
                    onChange={(event) => {
                      const file = event.target.files?.[0]
                      event.target.value = ''
                      if (file) onAddClip(file)
                    }}
                  />
                </label>
              )}
            </span>
            <ol className={styles.clipTrack} aria-label="Clips">
              {clips.map((clip, i) => {
                const name = clip.name
                const swap = (j: number) => {
                  const order = clips.map((c) => c.clip_id)
                  ;[order[i], order[j]] = [order[j], order[i]]
                  onReorderClips?.(order)
                }
                return (
                  <li
                    key={clip.clip_id}
                    className={styles.clip}
                    style={{ left: percent(clip.start), width: percent(clip.end - clip.start) }}
                    title={`${i + 1}. ${name}: ${range(clip.start, clip.end)}`}
                  >
                    <span className={styles.clipLabel}>
                      {i + 1}. {name}
                    </span>
                    {onReorderClips && (
                      <span className={styles.clipMoves}>
                        <button
                          type="button"
                          aria-label={`Move ${name} earlier`}
                          disabled={trimDisabled || i === 0}
                          onClick={() => swap(i - 1)}
                        >
                          ‹
                        </button>
                        <button
                          type="button"
                          aria-label={`Move ${name} later`}
                          disabled={trimDisabled || i === clips.length - 1}
                          onClick={() => swap(i + 1)}
                        >
                          ›
                        </button>
                      </span>
                    )}
                    {onRemoveClip && clips.length > 1 && (
                      <button
                        type="button"
                        className={styles.clipRemove}
                        aria-label={`Remove ${name}`}
                        title="Remove this clip and its edits (undo brings them back)"
                        disabled={trimDisabled}
                        onClick={() => onRemoveClip(clip.clip_id)}
                      >
                        ×
                      </button>
                    )}
                  </li>
                )
              })}
            </ol>
          </div>
        )}
        {/* Lanes scroll in a capped box, so many mask lanes (one per tracked face) never push
            the player off the screen. The playhead sits inside it, so it spans every lane. */}
        <div className={styles.scroll} data-testid="timeline-scroll">
          <div
            className={`${styles.body}${onSeek ? ` ${styles.scrub}` : ''}`}
            {...scrub}
            {...(onSeek && {
              role: 'slider',
              tabIndex: 0,
              'aria-label': 'Playhead',
              'aria-valuemin': 0,
              'aria-valuemax': Math.round(total * 10) / 10,
              'aria-valuenow': Math.round((time ?? 0) * 10) / 10,
              'aria-valuetext': formatTime(screen(time ?? 0)),
              onKeyDown: seekByKey,
            })}
          >
            <ul className={styles.lanes} aria-label="Timeline lanes">
              {lanes.length === 0 && (
                <li className={styles.emptyLane}>
                  Edits land here as lanes: <span className={`${styles.tag} ${styles.mask}`}>Mask</span>
                  <span className={`${styles.tag} ${styles.cut}`}>Cut</span>
                  <span className={`${styles.tag} ${styles.mute}`}>Mute</span>
                  <span className={`${styles.tag} ${styles.filter}`}>Filter</span>
                </li>
              )}
              {maskLanes.length > 0 && (
                <li className={styles.group}>
                  <span className={`${styles.tag} ${styles.mask}`}>Mask</span>
                  <span className={styles.count}>
                    {maskLanes.length} {maskLanes.length === 1 ? 'target' : 'targets'}
                  </span>
                  {maskLanes.length > FOLD_AT && (
                    <button
                      type="button"
                      className={styles.fold}
                      aria-expanded={masksOpen}
                      onPointerDown={(event) => event.stopPropagation()}
                      onClick={() => setFold(!masksOpen)}
                    >
                      {masksOpen ? 'Fold' : 'Show each'}
                    </button>
                  )}
                </li>
              )}
              {masksOpen
                ? maskLanes.map(renderLane)
                : maskLanes.length > 0 &&
                  renderLane({
                    id: 'All targets',
                    name: 'All targets',
                    kind: 'mask',
                    spans: maskLanes.flatMap((lane) => lane.spans),
                  })}
              {otherLanes.map(renderLane)}
            </ul>
            <span className={styles.playheadRail} ref={rail} aria-hidden="true">
              {/* What's cut isn't on screen: grey it across every lane. */}
              {state.cuts.map((c) => (
                <span
                  key={`gone-${c.start}`}
                  className={styles.cutShade}
                  style={{ left: percent(c.start), width: percent((c.end ?? total) - c.start) }}
                />
              ))}
              {time !== undefined && <span className={styles.playhead} style={{ left: percent(time) }} />}
            </span>
          </div>
        </div>
        {state.rules.length > 0 && (
          <p className={styles.rules}>
            Standing rules: {state.rules.map(describeRule).join('; ')}
          </p>
        )}
      </div>
    </Panel>
  )
}

const RULE_EFFECT: Record<Rule['effect']['type'], string> = {
  blur: 'blur',
  pixelate: 'pixelate',
  box: 'black box',
  remove: 'remove', // a standing rule can't remove (F-16); here so every effect has a name
}

/** A standing rule (F-51) in plain words: "blur every face (whole video)". */
function describeRule(rule: Rule): string {
  const what = `${RULE_EFFECT[rule.effect.type]} every ${rule.category.replace(/_/g, ' ')}`
  const except = rule.except_identities.length ? ` except ${rule.except_identities.join(', ')}` : ''
  const r = rule.time_range
  const when =
    r === null || (r.start === 0 && r.end === null)
      ? 'whole video'
      : r.end === null
        ? `${formatAt(r.start)} on`
        : `${formatAt(r.start)}–${formatAt(r.end)}`
  return `${what}${except} (${when})`
}
