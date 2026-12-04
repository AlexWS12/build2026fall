import { useState } from 'react'
import type { ReviewItem, ReviewReply, TimelineState, Track } from '../api/types'
import { Panel } from './Panel'
import styles from './ReviewPanel.module.css'
import { formatAt, toScreen, trackNames } from './timeline'

const KIND_LABEL: Record<ReviewItem['kind'], string> = {
  lost: 'Target lost',
  no_track: 'No position data',
  uncertain: 'Unsure detection',
  gap: 'Detection gap',
}

/** The stretches of the masks to check (F-41): go to one, then confirm it as it is or cut it out. */
export function ReviewPanel({
  review,
  reviewError,
  tracks,
  state = null,
  busy,
  className,
  onSeek,
  onReview,
  onHoverTrack,
}: {
  review: ReviewReply | null
  /** Why the queue couldn't be read, when it couldn't. */
  reviewError: string | null
  tracks: Track[]
  /** The timeline, so times read on screen (after cuts), as chat requests do. */
  state?: TimelineState | null
  /** True while the project is doing anything else; the server refuses a second request. */
  busy: boolean
  className?: string
  onSeek: (seconds: number) => void
  onReview: (itemId: string, action: 'confirm' | 'cut') => void
  /** The item's target, while the pointer or focus is on it (to outline it in the player). */
  onHoverTrack?: (trackId: string | null) => void
}) {
  // Collapsing only hides the list: the count stays in the title bar, so nothing to check is
  // ever out of sight without saying so.
  const [collapsed, setCollapsed] = useState(false)
  const names = trackNames(tracks)
  const count = review?.items.length ?? 0
  const nothing = review !== null && count === 0
  const badge =
    count > 0 ? (
      <span className={styles.badge}>{count} to check</span>
    ) : nothing && review.analysed ? (
      <span className={styles.badgeOk}>All clear</span>
    ) : null
  return (
    <Panel
      title="Review"
      badge={badge}
      collapsed={collapsed}
      onToggle={() => setCollapsed((c) => !c)}
      className={className}
    >
      {reviewError && <p role="alert">Couldn't load the review queue: {reviewError}</p>}
      {review && !review.analysed && (
        <p className={styles.warning}>
          This video hasn't been analysed, so masks on detected targets cover the whole frame.
          Analyse it to review them.
        </p>
      )}
      {review && review.items.length > 0 && (
        <ol className={styles.items} aria-label="Review items">
          {review.items.map((item) => {
            const at = (t: number) => formatAt(state ? toScreen(state, t) : t)
            const range = `${at(item.start)}–${at(item.end)}`
            const who = names.get(item.track_id) ?? item.label ?? item.track_id
            const what = `${KIND_LABEL[item.kind]}, ${who}, ${range}`
            const seconds = item.end - item.start
            const length = seconds < 0.05 ? '<0.1' : seconds.toFixed(1)
            const goTo = `Go to ${at(item.start)}`
            const hover = {
              onMouseEnter: () => onHoverTrack?.(item.track_id),
              onMouseLeave: () => onHoverTrack?.(null),
              onFocus: () => onHoverTrack?.(item.track_id),
              onBlur: () => onHoverTrack?.(null),
            }
            return (
              <li key={item.item_id} className={styles.item} {...hover}>
                <button
                  type="button"
                  className={styles.row}
                  title={goTo}
                  aria-label={`${goTo}: ${what}`}
                  onClick={() => onSeek(item.start)}
                >
                  <span className={styles.kind}>{KIND_LABEL[item.kind]}</span>
                  <span className={styles.track}>{who}</span>
                  <span className={styles.range}>{range}</span>
                  {item.rule_id && <span className={styles.kind}>standing rule</span>}
                </button>
                {/* A rule's stretch can't be confirmed (F-51): cut it or drop the rule. */}
                {!item.rule_id && (
                  <button
                    type="button"
                    className={styles.button}
                    disabled={busy}
                    aria-label={`Confirm ${what}`}
                    onClick={() => onReview(item.item_id, 'confirm')}
                  >
                    Confirm
                  </button>
                )}
                <button
                  type="button"
                  className={`${styles.button} ${styles.quiet}`}
                  disabled={busy}
                  title="Cut this stretch out of the video. Undo brings it back."
                  aria-label={`Cut ${length} s: ${what}`}
                  onClick={() => onReview(item.item_id, 'cut')}
                >
                  Cut {length} s
                </button>
              </li>
            )
          })}
        </ol>
      )}
      {review && nothing && review.analysed && <p className={styles.hint}>Nothing to check.</p>}
      {review && review.held_seconds > 0 && nothing && (
        <p className={styles.hint}>
          {review.held_seconds.toFixed(1)} s of boxes held just past a track's end aren't listed.
        </p>
      )}
      {review && review.rules_not_audited.length > 0 && (
        <p className={styles.hint}>Standing rules can't be checked until the video is analysed.</p>
      )}
    </Panel>
  )
}
