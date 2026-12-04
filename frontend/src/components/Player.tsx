import { useEffect, useImperativeHandle, useRef, useState, type CSSProperties, type Ref } from 'react'
import type {
  Box,
  CorrectBoxRequest,
  Diarization,
  Selection,
  ShapeFrame,
  TargetRequest,
  TimelineState,
  Track,
} from '../api/types'
import { BoxEditor } from './BoxEditor'
import { Panel } from './Panel'
import styles from './Player.module.css'
import {
  backgroundAt,
  boxAt,
  cutAt,
  masksAt,
  mutedAt,
  outputDuration,
  shapeAt,
  type PreviewBackground,
  type PreviewMask,
} from './preview'
import { TargetBar, TargetLayer, type TargetAction } from './TargetLayer'
import { EFFECTS, lostGapAround, type EffectType } from './targets'
import { formatAt, formatTime, toScreen, trackNames } from './timeline'

export interface PlayerHandle {
  /** Move the playhead to a source time, in seconds. */
  seek(seconds: number): void
}

type Mode = 'preview' | 'original'

/**
 * Plays the source video. In preview mode it shows the timeline's edits as it plays: masks are
 * drawn over the picture, cut ranges are skipped and muted ranges are silent. That preview is
 * made in the browser and is approximate; the export is the exact render.
 */
export function Player({
  src,
  aspect,
  duration,
  state,
  tracks,
  shapes,
  highlight,
  className,
  handle,
  onTime,
  onDuration,
  onRemoveMasks,
  onMaskEffect,
  onCorrectBox,
  onTarget,
  selection = null,
  onSelect,
  editable = false,
  analysed = false,
  previewWaiting = false,
  captionsSrc,
  captionsLang,
  speakers = null,
}: {
  src: string | null
  /** Width over height of the picture, when the server knows it. */
  aspect?: number | null
  /** Seconds of source video, once known. */
  duration?: number | null
  state?: TimelineState | null
  tracks?: Track[]
  /** Masked targets' shapes by track id (F-15); without one a mask is its box. */
  shapes?: Record<string, ShapeFrame[]>
  /** A track to outline and name on the picture (hovered in the timeline or review list). */
  highlight?: string | null
  className?: string
  handle?: Ref<PlayerHandle>
  onTime?: (seconds: number) => void
  onDuration: (seconds: number) => void
  /** Hand edit (F-42): remove a mask the viewer clicked. Without it, masks aren't clickable. */
  onRemoveMasks?: (trackIds: string[], label: string) => void
  /** Hand edit (F-42): switch a selected mask to another effect. Without it, no effect buttons. */
  onMaskEffect?: (trackIds: string[], effect: EffectType, label: string) => void
  /** Hand edit (F-42): move a selected mask's box on the frame shown. Without it, no Move box. */
  onCorrectBox?: (correction: CorrectBoxRequest, label: string) => void
  /** Hand edit (F-14): mask what was clicked or boxed. Without it, there's no target mode. */
  onTarget?: (target: TargetRequest) => void
  /** What the user pointed at for the next chat message (F-66), drawn on its frame. */
  selection?: Selection | null
  /** Point at something for the chat (F-66). Without it, target mode only masks. */
  onSelect?: (selection: Selection) => void
  /** Whether a hand edit can start now (nothing else in flight). */
  editable?: boolean
  /** Whether `tracks` come from an analysis. Standing rules cover the whole frame until then
   * (fail closed), as the export refuses them. */
  analysed?: boolean
  /** An F-44 preview is waiting for Apply or Discard (hand edits wait for it). */
  previewWaiting?: boolean
  /** Subtitles (F-61) as WebVTT timed to the source video; the player skips cuts itself. */
  captionsSrc?: string | null
  /** Language of the subtitles, e.g. 'en'. */
  captionsLang?: string
  /** Who spoke when (F-32), so a speaker mute is heard while that speaker talks. */
  speakers?: Diarization | null
}) {
  const video = useRef<HTMLVideoElement>(null)
  const [mode, setMode] = useState<Mode>('preview')
  const [time, setTime] = useState(0)
  const [measuredAspect, setMeasuredAspect] = useState<number | null>(null)
  /** The source the browser couldn't decode (an unsupported codec), so the player can say so. */
  const [failedSrc, setFailedSrc] = useState<string | null>(null)
  /** True while the preview, not the viewer, is holding the sound off. */
  const forcedMute = useRef(false)
  const [targeting, setTargeting] = useState(false)
  const [effect, setEffect] = useState<EffectType>('blur')
  const [action, setAction] = useState<TargetAction>('mask')
  const pointing = action === 'point' && !!onSelect

  const [captionsOn, setCaptionsOn] = useState(false)
  const previewing = mode === 'preview' && !!state

  useImperativeHandle(handle, () => ({
    seek(seconds) {
      if (video.current) video.current.currentTime = seconds
    },
  }))

  function tick() {
    const element = video.current
    if (!element) return
    let t = element.currentTime
    if (previewing) {
      const cut = cutAt(state, t)
      if (cut) {
        if (cut.end === null || cut.end >= element.duration) {
          // Cut to the end: the edited video stops here.
          element.pause()
          t = cut.start
        } else {
          t = cut.end
        }
        element.currentTime = t
      }
      const silent = mutedAt(state, t, speakers)
      if (silent && !element.muted) {
        element.muted = true
        forcedMute.current = true
      } else if (!silent && forcedMute.current) {
        element.muted = false
        forcedMute.current = false
      }
    } else if (forcedMute.current) {
      element.muted = false
      forcedMute.current = false
    }
    setTime(t)
    onTime?.(t)
  }

  // Follow playback every frame, so masks stay on their targets between `timeupdate` events.
  const tickRef = useRef(tick)
  useEffect(() => {
    tickRef.current = tick
  })
  const [playing, setPlaying] = useState(false)
  useEffect(() => {
    if (!playing || typeof requestAnimationFrame !== 'function') return
    let frame = requestAnimationFrame(function loop() {
      tickRef.current()
      frame = requestAnimationFrame(loop)
    })
    return () => cancelAnimationFrame(frame)
  }, [playing])

  // The CC button decides whether the subtitles show. They follow the edits, so they show over
  // the edited preview only. The browser would draw them inside the <video>, under the masks, so
  // a blur over the bottom of the frame blurred the caption too (dry run 3, bug 2). The track
  // stays 'hidden' (loaded, never drawn) and the active cue is drawn in our own layer above the
  // masks. A new file after an edit is a new <track> (keyed by its URL), so it's followed again.
  const showCaptions = captionsOn && mode === 'preview'
  const [cue, setCue] = useState<{ src: string; text: string | null } | null>(null)
  useEffect(() => {
    const track = video.current?.textTracks?.[0]
    if (!captionsSrc || !track) return
    hideTrack(track)
    const update = () => setCue({ src: captionsSrc, text: cueText(track) })
    update()
    track.addEventListener('cuechange', update)
    return () => track.removeEventListener('cuechange', update)
  }, [captionsSrc, src])
  /** The caption to draw now: only the current file's, so an old file's cue never lingers. */
  const caption = showCaptions && cue && cue.src === captionsSrc ? cue.text : null

  // Switching mode, or an edit landing, takes effect on the frame being shown.
  useEffect(() => {
    tickRef.current()
  }, [mode, state])

  const masks = previewing ? masksAt(state, tracks ?? [], time, analysed) : []
  /** A background edit (F-63), drawn under the masks, as the export draws it after them from the
   * masked frame: neither shows what the other hides. */
  const background = previewing ? backgroundAt(state, tracks ?? [], time, analysed) : null
  /** The shape to clip an explicit mask to (F-15). Standing rules' masks stay boxes, as in
   * the export, which only makes shapes for the tracks the timeline masks by id. */
  const shapeOf = (mask: PreviewMask): ShapeFrame | null =>
    mask.box && !mask.ruleId ? shapeAt(shapes?.[mask.trackId], time) : null
  const names = trackNames(tracks ?? [])
  const nameOf = (trackId: string) => names.get(trackId) ?? trackId
  const [picked, setPicked] = useState<string | null>(null)
  // A selection only lasts while its mask is still shown (undo, another edit, or time moving on
  // can take it away), so Remove never acts on something the viewer can't see.
  const selected = picked && masks.some((m) => !m.ruleId && m.trackId === picked) ? picked : null
  const selectedMask = selected ? masks.find((m) => !m.ruleId && m.trackId === selected) : undefined
  const selectedTrack = selected ? (tracks ?? []).find((t) => t.track_id === selected) : undefined
  /** The box being corrected (F-42) and the frame it's on. It only counts while that mask is
   * still selected and the picture hasn't moved: a box belongs to one frame. */
  const [fixing, setFixing] = useState<{ trackId: string; t: number; box: Box } | null>(null)
  const correcting =
    fixing && selected === fixing.trackId && Math.abs(time - fixing.t) < 1e-3 ? fixing : null
  /** Where the selected target was lost around this frame: Move box can't fix a box there (the
   * server refuses it on Save), so it's off and says why up front. */
  const lostGap = selectedTrack ? lostGapAround(selectedTrack, time) : null
  const masked = new Set(
    Object.entries(state?.masks ?? {})
      .filter(([, spans]) => spans.length > 0)
      .map(([trackId]) => trackId),
  )
  /** A time as the viewer reads it: on screen (after cuts) in preview, as chat replies say it. */
  const shown = (t: number) => formatAt(previewing && state ? toScreen(state, t) : t)
  // In target mode clicks go to the target layer (F-14), so masks aren't selectable under it;
  // while a box is corrected, they go to the box editor.
  const clickable = !!onRemoveMasks && previewing && !targeting && !correcting

  function pick(event: React.MouseEvent<HTMLElement>) {
    // The smallest mask under the click: in a crowd a face sits inside a bigger head box.
    const stage = event.currentTarget.parentElement?.getBoundingClientRect()
    if (!stage) return
    const x = (event.clientX - stage.left) / stage.width
    const y = (event.clientY - stage.top) / stage.height
    // A standing rule's mask isn't removed by hand (remove_mask can't): only explicit masks.
    const hit = masks
      .filter(({ ruleId }) => !ruleId)
      .filter(({ box }) => !box || (x >= box[0] && x <= box[2] && y >= box[1] && y <= box[3]))
      .sort((a, b) => area(a) - area(b))[0]
    setPicked(hit && hit.trackId !== selected ? hit.trackId : null)
  }

  function remove() {
    if (!selected || !onRemoveMasks || !editable || correcting) return
    onRemoveMasks([selected], nameOf(selected))
    setPicked(null)
  }

  function restyle(type: EffectType) {
    if (!selected || !onMaskEffect || !editable || selectedMask?.effect.type === type) return
    onMaskEffect([selected], type, nameOf(selected))
  }

  function startFixing() {
    if (!selected || !selectedTrack || lostGap) return
    // A box is corrected on one frame: hold the picture still.
    video.current?.pause()
    const t = video.current?.currentTime ?? time
    setTime(t)
    setFixing({ trackId: selected, t, box: boxAt(selectedTrack, t) })
  }

  function saveBox() {
    if (!correcting || !onCorrectBox || !editable) return
    onCorrectBox(
      { track_id: correcting.trackId, t: correcting.t, box: correcting.box },
      nameOf(correcting.trackId),
    )
    // The masks move onto a corrected copy of the track, so this selection ends.
    setFixing(null)
    setPicked(null)
  }

  const removeRef = useRef(remove)
  const correctingRef = useRef(correcting)
  useEffect(() => {
    removeRef.current = remove
    correctingRef.current = correcting
  })
  useEffect(() => {
    if (!selected) return
    function onKey(event: KeyboardEvent) {
      // Typing in the chat must never delete a mask. The target can be the window itself.
      const target = event.target
      if (target instanceof Element && target.closest('input, textarea, [contenteditable="true"]'))
        return
      if (correctingRef.current) {
        // Correcting a box: Esc goes back to the selection, and Delete never removes it unseen.
        if (event.key === 'Escape') setFixing(null)
        return
      }
      if (event.key === 'Delete' || event.key === 'Backspace') {
        event.preventDefault()
        removeRef.current()
      } else if (event.key === 'Escape') {
        setPicked(null)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selected])

  function startTargeting() {
    // A box is drawn on one frame: hold the picture still while the viewer aims.
    video.current?.pause()
    // A selected mask can't stay selected under the target layer: Delete would remove it unseen.
    setPicked(null)
    setTargeting(true)
  }

  function target(where: Pick<TargetRequest, 'point' | 'box'>) {
    const t = video.current?.currentTime ?? time
    // Pointing out only remembers it for the chat: nothing goes to the server yet.
    if (pointing) return onSelect?.({ t, ...where })
    if (!onTarget || !editable) return
    onTarget({ t: video.current?.currentTime ?? time, effect, ...where })
  }

  useEffect(() => {
    if (!targeting) return
    function onKey(event: KeyboardEvent) {
      const element = event.target
      if (element instanceof Element && element.closest('input, textarea, [contenteditable="true"]'))
        return
      if (event.key === 'Escape') setTargeting(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [targeting])
  // Only while the target is on screen: outside its track there's no box worth pointing at.
  const highlighted = highlight ? (tracks ?? []).find((t) => t.track_id === highlight) : undefined
  const frames = highlighted?.keyframes ?? []
  const onScreen =
    highlighted && frames.length > 0 && time >= frames[0].t && time <= frames[frames.length - 1].t
  const outline = onScreen ? boxAt(highlighted, time) : null
  const outlineName = highlighted ? (trackNames(tracks ?? []).get(highlighted.track_id) ?? '') : ''
  const ratio = aspect || measuredAspect
  const output = state && duration ? outputDuration(state, duration) : null

  // Original mode plays the unedited video, which the subtitles don't match, so CC is preview-only.
  const cc = src && captionsSrc && (!state || mode === 'preview') && (
    <button
      type="button"
      className={styles.cc}
      aria-pressed={captionsOn}
      title={captionsOn ? 'Hide subtitles' : 'Show subtitles'}
      onClick={() => setCaptionsOn((on) => !on)}
    >
      CC
    </button>
  )
  const modes = src && state && (
    <div className={styles.actions}>
      {onTarget && (
        <button
          type="button"
          className={styles.target}
          aria-pressed={targeting}
          title="Click a target or draw a box around something to blur it"
          onClick={() => (targeting ? setTargeting(false) : startTargeting())}
        >
          Target
        </button>
      )}
      <div className={styles.modes} role="group" aria-label="What the player shows">
        <button type="button" aria-pressed={mode === 'preview'} onClick={() => setMode('preview')}>
          Preview
        </button>
        <button
          type="button"
          aria-pressed={mode === 'original'}
          onClick={() => setMode('original')}
        >
          Original
        </button>
      </div>
    </div>
  )

  return (
    <Panel
      title="Player"
      actions={
        cc || modes ? (
          <>
            {cc}
            {modes}
          </>
        ) : undefined
      }
      className={className}
    >
      {src ? (
        <div className={styles.player}>
          <div className={styles.well}>
            <div className={styles.stage} style={{ '--ratio': ratio ?? 16 / 9 } as CSSProperties}>
              <video
                ref={video}
                className={styles.video}
                src={src}
                controls
                onLoadedMetadata={(event) => {
                  const { duration: seconds, videoWidth, videoHeight } = event.currentTarget
                  if (Number.isFinite(seconds)) onDuration(seconds)
                  if (videoWidth && videoHeight) setMeasuredAspect(videoWidth / videoHeight)
                }}
                onError={() => setFailedSrc(src)}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onEnded={() => setPlaying(false)}
                onTimeUpdate={tick}
                onSeeked={tick}
              >
                {captionsSrc && (
                  <track
                    // A new file is a new track, so every browser loads it after an edit.
                    key={captionsSrc}
                    kind="subtitles"
                    src={captionsSrc}
                    srcLang={captionsLang ?? 'en'}
                    label="Subtitles"
                    onLoad={(event) => {
                      // Cues are read once loaded; 'hidden' again in case the browser reset it.
                      const track = event.currentTarget.track ?? video.current?.textTracks?.[0]
                      if (!track || !captionsSrc) return
                      hideTrack(track)
                      setCue({ src: captionsSrc, text: cueText(track) })
                    }}
                  />
                )}
              </video>
              <div className={styles.overlay} aria-hidden={clickable ? undefined : true}>
                {background && (
                  <span
                    className={styles.background}
                    style={backgroundStyle(background)}
                    data-testid="background"
                  />
                )}
                {masks.map((mask) =>
                  clickable && !mask.ruleId ? (
                    <button
                      type="button"
                      key={maskKey(mask)}
                      className={`${styles.mask} ${styles[mask.effect.type]} ${styles.pickable}${
                        mask.trackId === selected ? ` ${styles.selected}` : ''
                      }`}
                      // A selected mask shows its whole box, so its highlight isn't clipped.
                      style={maskStyle(mask, mask.trackId === selected ? null : shapeOf(mask))}
                      aria-label={`Select the mask on ${nameOf(mask.trackId)}`}
                      aria-pressed={mask.trackId === selected}
                      onClick={pick}
                    />
                  ) : (
                    <span
                      key={maskKey(mask)}
                      className={`${styles.mask} ${styles[mask.effect.type]}${
                        shapeOf(mask) ? ` ${styles.shaped}` : ''
                      }`}
                      style={maskStyle(mask, shapeOf(mask))}
                    />
                  ),
                )}
                {outline && (
                  <span className={styles.outline} style={boxStyle(outline)}>
                    <span className={styles.outlineName}>{outlineName}</span>
                  </span>
                )}
                {selection && Math.abs(time - selection.t) <= POINTED_SHOWN_S && (
                  <span
                    className={selection.box ? styles.pointed : styles.pointedDot}
                    style={pointedStyle(selection)}
                    data-testid="pointed"
                  />
                )}
              </div>
              {highlighted && !onScreen && (
                <span className={styles.offscreen}>
                  {outlineName} isn't on screen at {formatTime(time)}
                </span>
              )}
              {correcting && (
                <BoxEditor
                  box={correcting.box}
                  label={nameOf(correcting.trackId)}
                  onChange={(box) => setFixing({ ...correcting, box })}
                />
              )}
              {targeting && (
                <TargetLayer
                  tracks={tracks ?? []}
                  masked={masked}
                  time={time}
                  disabled={!pointing && !editable}
                  onPoint={(point) => target({ point })}
                  onBox={(box) => target({ box })}
                />
              )}
              {/* Last in the stage, so it's drawn above the masks, outlines and target layer;
                  clicks go through it. */}
              {caption && (
                <div className={styles.captions} data-testid="captions">
                  <span>{caption}</span>
                </div>
              )}
            </div>
          </div>
          {failedSrc === src && (
            <p className={styles.unplayable} role="alert">
              This browser can&apos;t play this video&apos;s format, so the preview can&apos;t show it.
              Re-encode it as H.264 MP4 (
              <code>ffmpeg -i in.mov -c:v libx264 -pix_fmt yuv420p -c:a aac out.mp4</code>) and upload
              that.
            </p>
          )}
          {selected && correcting && (
            <div className={styles.selection} role="group" aria-label="Correct the box">
              <span>
                Move the box onto <strong>{nameOf(selected)}</strong>
              </span>
              <button type="button" onClick={saveBox} disabled={!editable}>
                Save box
              </button>
              <button type="button" className={styles.quiet} onClick={() => setFixing(null)}>
                Cancel
              </button>
              <span className={styles.hint}>
                Drag it, or a corner to resize. It fixes this frame; Undo puts it back.
              </span>
            </div>
          )}
          {selected && !correcting && (
            <div className={styles.selection} role="group" aria-label="Selected mask">
              <span>
                <strong>{nameOf(selected)}</strong> selected
              </span>
              {onMaskEffect && (
                <div className={styles.effects} role="group" aria-label="Effect">
                  {EFFECTS.map(({ type, label }) => (
                    <button
                      key={type}
                      type="button"
                      aria-pressed={selectedMask?.effect.type === type}
                      disabled={!editable}
                      onClick={() => restyle(type)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              )}
              {onCorrectBox && selectedTrack && (
                <button
                  type="button"
                  className={styles.quiet}
                  onClick={startFixing}
                  disabled={!editable || !!lostGap}
                  title={
                    lostGap
                      ? "The target was lost here, so its box can't be moved on this frame"
                      : 'Drag the box to where the target really is on this frame'
                  }
                >
                  Move box
                </button>
              )}
              <button type="button" onClick={remove} disabled={!editable}>
                {REMOVE_LABEL[selectedMask?.effect.type ?? 'blur']}
              </button>
              <button type="button" className={styles.quiet} onClick={() => setPicked(null)}>
                Cancel
              </button>
              <span className={styles.hint}>
                {previewWaiting
                  ? 'Apply or discard the preview first.'
                  : 'Delete removes it, Esc cancels. Undo brings it back.'}
                {onCorrectBox && selectedTrack && lostGap && !previewWaiting && (
                  <>
                    {' '}
                    The target was lost from {shown(lostGap[0])} to {shown(lostGap[1])}, so Move
                    box can&apos;t fix it here; draw a box with Target instead.
                  </>
                )}
              </span>
            </div>
          )}
          {targeting && (
            <TargetBar
              effect={effect}
              busy={!editable}
              waiting={previewWaiting}
              action={pointing ? 'point' : 'mask'}
              onAction={onSelect ? setAction : undefined}
              onEffect={setEffect}
              onDone={() => setTargeting(false)}
            />
          )}
          <div className={styles.bar}>
            {/* In preview the clock reads the edited video's time, as chat requests do (bug 3);
                the untouched source reads its own. */}
            <span className={styles.clock}>
              {previewing && state ? formatTime(toScreen(state, time)) : formatTime(time)}
              {duration ? (
                <span>
                  {' '}
                  / {formatTime(previewing && output !== null ? output : duration)}
                </span>
              ) : null}
            </span>
            {output !== null && duration && output < duration && (
              <span className={styles.note}>
                Exports as <span className={styles.clock}>{formatTime(output)}</span> after cuts
              </span>
            )}
            {state && (
              <span className={styles.note}>
                {mode === 'preview'
                  ? 'An approximate preview. The export is the exact render.'
                  : 'Showing the untouched source.'}
              </span>
            )}
          </div>
        </div>
      ) : (
        <p className={styles.empty}>No video yet. Upload one to start.</p>
      )}
    </Panel>
  )
}

/**
 * The background edit's layer (F-63): the whole frame blurred or filled, with a hole for each
 * kept person's padded box. The holes are an SVG mask (alpha), so overlapping boxes stay one hole.
 * The blur's size is approximate, like the rest of the preview; the export keeps a person by their
 * shape when a segmenter is set, the preview always by the box.
 */
function backgroundStyle({ effect, keep }: PreviewBackground): CSSProperties {
  const look: CSSProperties =
    effect.type === 'blur'
      ? {
          backdropFilter: `blur(${Math.round(4 + 8 * (effect.strength ?? 0.5))}px)`,
          WebkitBackdropFilter: `blur(${Math.round(4 + 8 * (effect.strength ?? 0.5))}px)`,
        }
      : { background: effect.color ?? '#000' }
  if (keep.length === 0) return look
  const holes = keep
    .map(
      ([x1, y1, x2, y2]) =>
        `<rect x="${x1 * 1000}" y="${y1 * 1000}" width="${(x2 - x1) * 1000}" ` +
        `height="${(y2 - y1) * 1000}" fill="black"/>`,
    )
    .join('')
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000" preserveAspectRatio="none">' +
    `<mask id="keep"><rect width="1000" height="1000" fill="white"/>${holes}</mask>` +
    '<rect width="1000" height="1000" mask="url(#keep)"/></svg>'
  const image = `url("data:image/svg+xml,${encodeURIComponent(svg)}")`
  return {
    ...look,
    maskImage: image,
    WebkitMaskImage: image,
    maskSize: '100% 100%',
    WebkitMaskSize: '100% 100%',
    maskRepeat: 'no-repeat',
    WebkitMaskRepeat: 'no-repeat',
  }
}

function maskStyle({ box }: PreviewMask, shape: ShapeFrame | null = null): CSSProperties {
  return box ? { ...boxStyle(box), ...shapeStyle(shape) } : { inset: 0 }
}

/** Clip the mask to the target's shape (an image whose alpha is the shape over the padded box). */
function shapeStyle(shape: ShapeFrame | null): CSSProperties {
  if (!shape) return {}
  const image = `url("${shape.image}")`
  return {
    maskImage: image,
    WebkitMaskImage: image,
    maskSize: '100% 100%',
    WebkitMaskSize: '100% 100%',
    maskRepeat: 'no-repeat',
    WebkitMaskRepeat: 'no-repeat',
  }
}

/** How far from its frame the pointed-at box is still drawn: it only marks that one frame. */
/** The selection bar's remove button, by the mask's effect (dry run 4, bug 4). */
const REMOVE_LABEL: Record<EffectType, string> = {
  blur: 'Remove blur',
  pixelate: 'Remove pixelation',
  box: 'Remove black box',
  remove: 'Bring back',
}

const POINTED_SHOWN_S = 0.25

function pointedStyle(selection: Selection): CSSProperties {
  if (selection.box) return boxStyle(selection.box)
  const [x, y] = selection.point ?? [0, 0]
  return { left: `${x * 100}%`, top: `${y * 100}%` }
}

function boxStyle([x1, y1, x2, y2]: readonly number[]): CSSProperties {
  return {
    left: `${x1 * 100}%`,
    top: `${y1 * 100}%`,
    width: `${(x2 - x1) * 100}%`,
    height: `${(y2 - y1) * 100}%`,
  }
}

/** Unique per overlay: a track can have an explicit mask and a standing rule's at once. */
const maskKey = ({ ruleId, trackId }: PreviewMask): string => `${ruleId ?? 'mask'}:${trackId}`

const area = ({ box }: PreviewMask): number => (box ? (box[2] - box[0]) * (box[3] - box[1]) : 1)

/** Loads the subtitle track (F-61) without the browser drawing it: the player draws it. */
function hideTrack(track: TextTrack) {
  track.mode = 'hidden'
}

const ENTITIES: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&nbsp;': ' ',
  '&lrm;': '',
  '&rlm;': '',
}

/** The subtitle text (F-61) showing now, as plain text: WebVTT tags like <v Speaker> or <i>
 * dropped, entities decoded, one line per active cue. Null when nothing is said now. */
function cueText(track: TextTrack): string | null {
  const cues = track.activeCues
  if (!cues || cues.length === 0) return null
  const lines = Array.from(cues, (cue) => {
    const raw = 'text' in cue ? String(cue.text) : ''
    return raw
      .replace(/<[^>]*>/g, '')
      .replace(/&(amp|lt|gt|quot|#39|nbsp|lrm|rlm);/g, (entity) => ENTITIES[entity] ?? entity)
      .trim()
  }).filter(Boolean)
  return lines.length ? lines.join('\n') : null
}
