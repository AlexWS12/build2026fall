import type { PreviewReply } from '../api/types'
import styles from './PreviewBar.module.css'
import { formatTime } from './timeline'

/**
 * A cut or keep waiting for a go-ahead (F-44). The player and the timeline already show the
 * result; this says how much it removes and lets a person apply or discard it. When the
 * timeline moved on and the edit no longer applies, or when it couldn't be read at all
 * (`error`), only Discard is left.
 */
export function PreviewBar({
  pending,
  error = null,
  busy,
  onAccept,
  onReject,
}: {
  pending: PreviewReply | null
  /** Reading the waiting edit failed: it can't be shown or applied, only discarded. */
  error?: string | null
  /** True while accepting or rejecting is in flight. */
  busy: boolean
  onAccept: () => void
  onReject: () => void
}) {
  const problem = pending
    ? pending.problem
    : `Couldn't read the waiting preview${error ? `: ${error}` : ''}.`
  const preview = pending?.preview
  const removed = preview ? preview.duration_before - preview.duration_after : 0
  return (
    <div className={styles.bar} role="group" aria-label="Preview of the proposed edit">
      <p className={styles.summary}>
        {problem || !preview ? (
          <span role="alert">{problem} It can only be discarded.</span>
        ) : (
          <>
            <strong>Previewing: nothing is applied yet.</strong>{' '}
            <span className={styles.numbers}>
              {formatTime(preview.duration_before)} → {formatTime(preview.duration_after)}
              {removed > 0 && ` (${formatTime(removed)} removed)`}
            </span>
          </>
        )}
      </p>
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.apply}
          disabled={busy || !!problem}
          onClick={onAccept}
        >
          Apply
        </button>
        <button type="button" className={styles.discard} disabled={busy} onClick={onReject}>
          Discard
        </button>
      </div>
    </div>
  )
}
